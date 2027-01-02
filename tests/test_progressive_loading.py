"""Native RAM preview selection, modal attachment and live refinement."""
import bpy
import dask.array as da
import numpy as np
import pytest
import zarr

from microscopynodes.importing import pipeline
from microscopynodes.io.metadata import calibrated_data
from microscopynodes.io.readers.zarr import RemoteStore, ZarrLoader
from microscopynodes.streaming import handlers
from microscopynodes.streaming.multiscale import Frustum, Level, plan_dynamic, plan_preview, plan_refinement, plan_view

from .test_ram_reload import reload_scene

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
    step = plan_refinement(levels, None, BUDGET, resident_step=preview.level.step, target=target)
    assert step.level.name == "s3" and step.intermediate
    assert plan_refinement(levels, None, BUDGET, resident_step=step.level.step, target=target) is target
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


@pytest.fixture
def interactive_request(tmp_path, monkeypatch, reload_scene):
    from types import SimpleNamespace
    from microscopynodes.streaming import dataset, multiscale
    from microscopynodes.ui.operators import gui_request
    from .test_ram_label_pyramids import pyramid

    scene, prefs = reload_scene
    # Keep real Blender nodes, a real reader process and a small four-level pyramid.
    # Drive the GUI timer manually in background pytest.
    app = SimpleNamespace(background=False, handlers=bpy.app.handlers, timers=bpy.app.timers,
                          is_job_running=bpy.app.is_job_running)
    ui = SimpleNamespace(app=app, context=bpy.context, data=bpy.data)
    monkeypatch.setattr(dataset, "bpy", ui)
    monkeypatch.setattr(pipeline, "bpy", ui)
    monkeypatch.setattr(handlers, "bpy", ui)
    monkeypatch.setattr(handlers, "_ensure_timer", lambda: None)
    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 128 << 10)
    monkeypatch.setattr(prefs, "ram_limit_mib", 16)
    path = pyramid(tmp_path / "interactive.zarr", "u1")
    # The overview misses the bright signal and has a different distribution.
    group = zarr.open_group(path, mode="r+")
    group["s0"][0] = np.broadcast_to(np.array([0, 10, 40, 80, 120, 240], "u1"), (96, 96, 16, 6)).reshape((96,)*3)
    scales = group.attrs["multiscales"]
    for i, size in [(2, 24), (3, 12)]:
        data = np.zeros((2, size, size, size), dtype="u1")
        data[:, size//4:3*size//4, size//4:3*size//4, size//4:3*size//4] = 5 - i
        group.create_array(f"s{i}", data=data, chunks=data.shape)
        scales[0]["datasets"].append(dict(path=f"s{i}", coordinateTransformations=[
            dict(type="scale", scale=[1, *([2**i] * 3)])]))
    group.attrs["multiscales"] = scales
    scene.MiN_input_file = str(path)
    scene.MiN_selected_array_option = "DYNAMIC"
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix == 0
        ch.labelmask = ch.ix == 1
    return gui_request(bpy.context)


def wait_until(done):
    import time
    deadline = time.monotonic() + 30
    while not done():
        assert time.monotonic() < deadline
        time.sleep(.005)


def attach_preview(request):
    job = pipeline.prepare_data(request, modal=True)
    stream = job.stream
    try:
        wait_until(lambda: job.poll(bpy.context))
        assert not handlers._streams and all(c.preview for c in stream.channels)
        ds = pipeline.apply_import(job)
    finally:
        job.close()
    return ds, stream


def test_preview_attachment_and_refinement(interactive_request, monkeypatch):
    from microscopynodes.streaming import dataset

    scene = bpy.context.scene
    commits = []
    pack = dataset.pack_samples

    def track(holder, channels, offline):
        commits.append([c.key[1] for c in channels])
        pack(holder, channels, offline)

    monkeypatch.setattr(dataset, "pack_samples", track)
    ds, stream = attach_preview(interactive_request)
    assert commits == [["s1", "s1"]]
    grid, mask = stream.channels
    assert len(grid.nodes) == 2
    assert grid.nodes[0].inputs["Size X"].default_value == 48
    assert tuple(mask.nodes[0].inputs["Voxel Size"].default_value) == (2.,)*3
    assert ds.holder.object.data.polygons
    scene.MiN_reload = ds.holder.object

    def refined():
        handlers._poll()
        if len(commits) == 1:
            assert "Loading s0" in scene.MiN_ram_status and "s1" in scene.MiN_ram_status.partition("Showing ")[2]
            assert grid.key[1] == mask.key[1] == "s1"
            return False
        return True

    wait_until(refined)
    assert commits == [["s1", "s1"], ["s0", "s0"]]
    assert all(n.inputs["Size X"].default_value == 96 for n in grid.nodes)
    assert tuple(mask.nodes[0].inputs["Voxel Size"].default_value) == (1.,)*3
    assert all(c.mode == "Multiscale" and not c.error for c in stream.channels)
    assert "s1" not in scene.MiN_ram_status


@pytest.mark.parametrize("mode", ["synchronous", "background", "fixed", "single"])
def test_direct_target(interactive_request, mode, monkeypatch):
    if mode == "background":
        monkeypatch.setattr(pipeline.bpy.app, "background", True)
    elif mode == "single":
        from microscopynodes.ui.preferences import addon_preferences
        monkeypatch.setattr(addon_preferences(), "ram_loading", "SINGLE")
        assert interactive_request.model.dynamic_scale
    elif mode == "fixed":
        interactive_request.model.dynamic_scale = False
    job = pipeline.prepare_data(interactive_request, modal=mode != "synchronous")
    try:
        wait_until(lambda: job.poll(bpy.context))
        assert all(c.key[1] == "s0" and not c.preview for c in job.stream.channels)
    finally:
        job.close()


def test_failed_mesh_retains_entire_preview(interactive_request, monkeypatch):
    ds, stream = attach_preview(interactive_request)
    original = ds.holder.object.data
    grid, mask = stream.channels
    receive = stream.receive_mesh
    failures = []

    def fail_mesh(job, result):
        failures.append(job)
        receive(job, RuntimeError("test refinement failure"))

    monkeypatch.setattr(stream, "receive_mesh", fail_mesh)

    def failed():
        handlers._poll()
        return mask.error and not grid.pending

    wait_until(failed)
    for _ in range(5):
        handlers._poll()
    assert "test refinement failure" in bpy.context.scene.MiN_progress_str
    assert len(failures) == 1
    assert ds.holder.object.data == original
    assert grid.key[1] == mask.key[1] == "s1"
    assert grid.nodes[0].inputs["Size X"].default_value == 48
    assert all(c.pending is None and c.staged_result is None for c in stream.channels)


def test_preview_becomes_target_when_budget_changes(interactive_request, monkeypatch):
    from microscopynodes.ui.preferences import addon_preferences

    ds, stream = attach_preview(interactive_request)
    original = ds.holder.object.data
    assert all(c.pending[2].level.name == "s0" for c in stream.channels)
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
    handlers._poll()
    assert ds.holder.object.data == original
    assert all(c.key[1] == "s1" and c.pending is None and not c.preview for c in stream.channels)
    assert all("preview" not in c.scale_label for c in stream.channels)


def test_include_change_during_refinement(interactive_request):
    from microscopynodes.importing import reload

    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    name = reload.bundle_input(ds.labelmask, mask.channel).name
    ds.labelmask.channels[name].inputs["Include"].value = False
    ds.labelmask.object.update_tag()

    def finished():
        handlers._poll()
        return not any(c.preview for c in stream.channels)

    wait_until(finished)
    assert grid.key[1] == "s0" and mask.key == ()
    assert not ds.holder.object.data.polygons
    assert not grid.error and not mask.error


def test_modal_replacement_skips_preview(interactive_request):
    from microscopynodes.ui.operators import gui_request

    ds, stream = attach_preview(interactive_request)
    scene = bpy.context.scene
    scene.MiN_reload = ds.holder.object
    scene.MiN_update_data = True
    request = gui_request(bpy.context)
    assert request.holder == stream.holder and request.model.dynamic_scale
    job = pipeline.prepare_data(request, modal=True)

    def ready():
        # Both registered streams and the modal import get timer events.
        handlers._poll()
        return job.poll(bpy.context)

    try:
        wait_until(ready)
        assert all(c.key[1] == "s0" and not c.preview for c in job.stream.channels)
    finally:
        job.close()


def finish_refinement(stream):
    def done():
        handlers._poll()
        assert not any(c.error for c in stream.channels)
        return all(not c.preview and c.refine is None for c in stream.channels)
    wait_until(done)


def test_target_calibration(interactive_request):
    import databpy as db

    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    assert grid.scale == 7
    volume = next(iter(ds.volume.channels.values()))
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    initial = threshold.value, volume.shader.contrast_limits, volume.shader.alpha_limits
    histogram = volume.shader._node("Histogram")
    original = [tuple(p.location) for p in histogram.mapping.curves[0].points]
    node = volume._raw_import
    node.inputs["Normalized"].default_value = False
    finish_refinement(stream)
    meta = grid.channel.products["grid"].metadata
    assert grid.scale == meta["data_max"] == 240
    assert meta["threshold"] != pytest.approx(initial[0])
    assert (threshold.value, volume.shader.contrast_limits, volume.shader.alpha_limits) == initial
    assert volume.shader._node("Histogram") == histogram
    assert original != [tuple(p.location) for p in histogram.mapping.curves[0].points]
    assert not node.inputs["Normalized"].default_value
    for n in grid.nodes:
        assert n.inputs["VDB Minimum"].default_value == pytest.approx(meta["vdb_min"])
        assert n.inputs["VDB Maximum"].default_value == pytest.approx(meta["vdb_max"])
        assert n.inputs["Original Maximum"].default_value == 240
    offset = node.inputs["Vertex Offset"].default_value * 3
    packed = db.named_attribute(stream.holder, "position").ravel()[offset:offset+96**3]
    np.testing.assert_allclose(np.unique(packed) * 240, [0, 10, 40, 80, 120, 240])
    assert mask.key[1] == "s0"


@pytest.mark.parametrize("explicit", [True, False])
def test_keep_manual_values(interactive_request, explicit):
    if explicit:
        viz = interactive_request.visualization[0]
        viz.iso_threshold = .21
        viz.contrast_limits = (.15, .81)
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    branch = next(iter(ds.volume.channels.values())).shader
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    if not explicit:
        branch.contrast_limits = [(0., .1), (.37, .82), (.91, .98)]
        threshold.value = .61
    branch.colormap = "viridis"
    branch.opacity = .44
    branch.emission = False
    alpha = branch.alpha_limits
    colors = [tuple(e.color) for e in branch.color_lut.color_ramp.elements]
    before = branch.contrast_limits, threshold.value, branch.opacity, branch.emission
    finish_refinement(stream)
    assert before == (branch.contrast_limits, threshold.value, branch.opacity, branch.emission)
    assert colors == [tuple(e.color) for e in branch.color_lut.color_ramp.elements]
    assert branch.alpha_limits == alpha


def test_edits_between_target_and_full_histogram(interactive_request):
    ds, stream = attach_preview(interactive_request)
    grid, _ = stream.channels
    branch = next(iter(ds.volume.channels.values())).shader
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    original = threshold.value
    threshold.keyframe_insert(frame=1)
    ramp = branch.alpha_ramp.color_ramp
    ramp.elements.new(.47)
    ramp.interpolation = "CONSTANT"
    alpha = [(e.position, tuple(e.color)) for e in ramp.elements]
    tree = branch.node_tree
    link = tree.links.new(tree.nodes.new("ShaderNodeValue").outputs[0], branch.contrast.inputs[0])
    contrast = branch.contrast_limits
    wait_until(lambda: handlers._poll() and not grid.preview)
    assert grid.refine is not None
    assert threshold.value == original
    assert branch.contrast_limits == contrast
    assert branch.contrast.inputs[0].links[0] == link
    display = branch._node("Histogram")
    display.label = "My histogram"
    finish_refinement(stream)
    assert grid.channel.products["grid"].metadata["histogram"].sum() == 96**3 * 5 // 6
    assert branch._node("Histogram") == display and display.label == "My histogram"
    assert branch.contrast_limits == contrast and threshold.value == original
    assert ramp.interpolation == "CONSTANT"
    assert alpha == [(e.position, tuple(e.color)) for e in ramp.elements]


def test_late_ramp_edit_and_driver(interactive_request):
    ds, stream = attach_preview(interactive_request)
    grid, _ = stream.channels
    branch = next(iter(ds.volume.channels.values())).shader
    alpha = branch.alpha_ramp.color_ramp.elements[0]
    before = alpha.position
    alpha.driver_add("position").driver.expression = str(before)
    wait_until(lambda: handlers._poll() and not grid.preview)
    assert grid.refine is not None
    branch.contrast_limits = (.24, .72)
    latest = branch.contrast_limits
    finish_refinement(stream)
    assert branch.contrast_limits == latest
    assert alpha.position == before


@pytest.mark.parametrize("change", ["none", "budget", "synchronous", "single"])
def test_progressive_native_steps(interactive_request, monkeypatch, change):
    from microscopynodes.streaming import multiscale
    from microscopynodes.ui.preferences import addon_preferences

    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 2048)
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    shader = next(iter(ds.volume.channels.values())).shader
    threshold = next(iter(ds.surface.channels.values())).inputs["Threshold"]
    shader.contrast_limits = (.15, .66)
    settings = shader.contrast_limits, shader.alpha_limits, threshold.value
    seen = []

    def step():
        assert not grid.error and not mask.error
        assert grid.key[1] == mask.key[1]
        assert settings == (shader.contrast_limits, shader.alpha_limits, threshold.value)
        level = grid.key[1]
        if not seen or seen[-1] != level:
            seen.append(level)
            assert grid.scale == {"s3": 2, "s2": 3, "s1": 7, "s0": 240}[level]
            assert grid.nodes[0].inputs["Original Maximum"].default_value == grid.scale
            assert tuple(mask.nodes[0].inputs["Voxel Size"].default_value) == (2**int(level[1]),)*3
            if level == "s3" and change == "single":
                assert addon_preferences().ram_loading == "PROGRESSIVE"
                monkeypatch.setattr(addon_preferences(), "ram_loading", "SINGLE")
            if level == "s2" and change == "budget":
                monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
        if not grid.preview and not mask.preview:
            return True
        if change == "synchronous":
            stream.refresh(interactive=False)
        else:
            handlers._poll()
        return False

    wait_until(step)
    assert seen == {"none": ["s3", "s2", "s1", "s0"], "budget": ["s3", "s2", "s1"],
                    "synchronous": ["s3", "s0"], "single": ["s3", "s0"]}[change]
    finish_refinement(stream)


def test_intermediate_mesh_limit_keeps_safe_level(interactive_request, monkeypatch):
    from microscopynodes.io.mesh_safety import MeshComplexityExceeded
    from microscopynodes.streaming import multiscale

    monkeypatch.setattr(multiscale, "_PREVIEW_BYTES", 2048)
    ds, stream = attach_preview(interactive_request)
    grid, mask = stream.channels
    attempts = []

    def too_complex(job):
        attempts.append(job.consumers[0][1][2].level.name)
        raise MeshComplexityExceeded("test safety limit")

    monkeypatch.setattr(handlers.pool, "_dispatch_mesh", too_complex)
    finish_refinement(stream)
    assert attempts == ["s2"]
    assert grid.key[1] == "s0" and mask.key[1] == "s3"
    assert ds.holder.object.data.polygons
    assert "mesh safety limit" in mask.scale_label
