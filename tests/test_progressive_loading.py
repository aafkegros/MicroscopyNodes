"""Metadata-only selection of one native RAM preview."""
import dask.array as da
import numpy as np
import pytest
import zarr

from microscopynodes.io.metadata import calibrated_data
from microscopynodes.io.readers.zarr import RemoteStore, ZarrLoader
from microscopynodes.streaming.multiscale import Frustum, Level, plan_dynamic, plan_preview, plan_view


REMOTE = "https://example.invalid/thin.zarr"
BUDGET = 64 << 20


@pytest.mark.parametrize("channel", [0, 1], ids=["volume", "labels"])
def test_grouped_remote_pyramid(tmp_path, monkeypatch, channel):
    # Dino-like storage. Only write metadata, with a ragged final group of Z slices.
    path = tmp_path / "thin.zarr"
    group = zarr.open_group(path, mode="w", zarr_format=2)
    shapes = [(231, 356, 378), (116, 178, 189), (58, 89, 95)]
    for i, shape in enumerate(shapes, 2):
        group.create_array(f"s{i}", shape=(7, *shape), chunks=(64, 1, 64, 64), dtype="u2")
    group = zarr.open_group(RemoteStore.from_url(path.as_uri(), read_only=True), mode="r")
    options = [dict(array=group[f"s{i}"], path=f"s{i}", identifier=i,
                    affine=np.diag([2.**i]*3 + [1.]).tolist()) for i in range(2, 5)]
    metadata = dict(options=options, axes_order="czyx", unit=1e-9, ch_names=list("ABCDEFG"))

    async def unexpected(*args, **kwargs):
        pytest.fail("Planning fetched data")

    monkeypatch.setattr(RemoteStore, "get", unexpected)
    sources = [calibrated_data(level.sources[channel])
               for level in ZarrLoader().native_options(REMOTE, metadata=metadata)]
    assert "_storage_chunks" not in sources[0].model_dump()
    levels = [Level.from_channel(source, sources[0]) for source in sources]
    target = plan_dynamic(levels, None, BUDGET)
    assert len(target.blocks) == 1044
    assert target.estimated_reads == 8316
    assert target.sample_bytes == 231 * 356 * 378 * 2
    assert plan_view(levels[1:], None, BUDGET).estimated_reads == 1044
    preview = plan_preview(levels, None, BUDGET, target=target)
    assert preview.level.name == "s4"
    assert preview.estimated_reads == 232
    assert preview.level.source["channel"] == channel
    assert target.level.name == "s2"
    for mib, name, overview in [(8, "s3", "s4"), (1, "s4", None)]:
        budget = mib << 20
        selected = plan_dynamic(levels, None, budget)
        assert selected.level.name == name
        candidate = plan_preview(levels, None, budget, target=selected)
        assert (candidate.level.name if candidate else None) == overview
    assert plan_preview(levels, None, BUDGET, target=target, rejected={("s4", (1,)*3)}) is None

    # A narrow view includes only the last ragged block on each axis.
    clip = np.eye(4)
    clip[:3, 3] = [-375, -353, -229]
    view = Frustum(clip)
    small = plan_dynamic(levels, view, BUDGET)
    assert small.estimated_reads == 7
    assert plan_preview(levels, view, BUDGET, target=small) is None


def test_local_preview_uses_view_and_skips_generated_scales():
    levels = [Level(str(i), da.empty((512 >> i,)*3, chunks=32, dtype="u2"),
                    (2**i,)*3, (0,)*3, 32**3*2, axes="xyz") for i in range(4)]
    clip = np.diag([1/100]*3 + [1.])
    clip[:3, 3] = -3.
    view = Frustum(clip)
    target = plan_dynamic(levels, view, BUDGET)
    assert target.level is levels[0]
    expected = plan_view(levels[1:], view, BUDGET)
    assert plan_preview(levels, view, BUDGET, target=target) == expected
    assert min(expected.lo) > 0
    # A full overview must also fit the preview byte cap.
    full = plan_dynamic(levels, None, 256 << 20)
    overview = plan_preview(levels, None, 256 << 20, target=full)
    assert overview.level is levels[2]
    assert overview.sample_bytes == 128**3 * 2
    assert plan_preview([levels[0], levels[0].sampled((4,)*3)], view, BUDGET, target=target) is None
    assert plan_preview(levels[:1], view, BUDGET, target=target) is None
    generated = plan_dynamic(levels, None, 4096)
    assert generated.level.stride != (1,)*3
    assert plan_preview(levels, None, 4096, target=generated) is None
    clip[:3, 3] = 4.
    offscreen = Frustum(clip)
    assert plan_dynamic(levels, offscreen, BUDGET) is None
    assert plan_preview(levels, offscreen, BUDGET, target=None) is None


@pytest.mark.parametrize("reads, eligible", [(1024, True), (1023, False)])
def test_remote_unknown_layout_requires_fourfold_improvement(reads, eligible):
    levels = [Level(str(step), da.empty((size, 1, 1), chunks=1, dtype="u1"),
                    (step, 1, 1), (0,)*3, 1, source={"source": REMOTE}, axes="xyz")
              for step, size in [(1, reads), (4, 256)]]
    target = plan_dynamic(levels, None, reads)
    assert target.estimated_reads == reads
    preview = plan_preview(levels, None, reads, target=target)
    assert (preview is not None) == eligible
