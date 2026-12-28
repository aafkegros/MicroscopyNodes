"""Phase 1 measurements through the real worker, Blender holder and import nodes."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

import bpy
import numpy as np
import pytest
import zarr

import microscopynodes as micn
from microscopynodes.blender_objects.holder import Holder
from microscopynodes.streaming import handlers
from microscopynodes.streaming.dataset import ChannelStream
from microscopynodes.streaming import reader_process
from microscopynodes.streaming.multiscale import Frustum
from microscopynodes.ui.preferences import addon_preferences


@pytest.fixture
def image(tmp_path, monkeypatch):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", "NONE")
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    path = tmp_path / "baseline.zarr"
    group = zarr.open_group(path, mode="w", zarr_format=2)
    # Both channels occupy the same storage chunks. Only X is chunked spatially.
    values = np.arange(1, 577, dtype="u2").reshape(2, 3, 4, 24)
    group.create_array("0", data=values, chunks=(2, 3, 4, 8), compressor=None)
    group.create_array("1", data=values[:, ::2, ::2, ::2], chunks=(2, 2, 2, 4), compressor=None)
    axes = [{"name": "c", "type": "channel"}]
    axes.extend({"name": a, "type": "space", "unit": "micrometer"} for a in "zyx")
    group.attrs["multiscales"] = [dict(version="0.4", axes=axes, datasets=[
        dict(path="0", coordinateTransformations=[dict(type="scale", scale=[1.] * 4)]),
        dict(path="1", coordinateTransformations=[dict(type="scale", scale=[1., 2., 2., 2.])])
    ])]
    try:
        yield path
    finally:
        handlers.stop_streams()


def start_probe(monkeypatch, tmp_path, active):
    """Start with empty worker caches while keeping Blender's current packed view."""
    reader = handlers.pool.reader
    reader.close()
    report = tmp_path / "batch.json"
    probe = Path(__file__).with_name("ram_reader_probe.py")

    def launch(command, **kwargs):
        python, isolated, worker, *wheels = command
        return subprocess.Popen([python, isolated, str(probe), str(report), worker, *wheels], **kwargs)

    monkeypatch.setattr(reader_process, "subprocess", SimpleNamespace(
        Popen=launch, PIPE=subprocess.PIPE, CREATE_NO_WINDOW=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    metrics = Counter()
    results = reader._results
    pack = Holder.pack_volume_data
    apply_inputs = ChannelStream.apply_inputs
    requested = {}

    def delivery(channel, nodes=None):
        apply_inputs(channel, nodes)
        for node in channel.nodes if nodes is None else nodes:
            metrics["deliveries"] += 1
            if tuple(node.inputs["Grid Origin"].default_value) != requested[channel]:
                metrics["stale"] += 1

    def resident():
        return sum(len(s.holder.data.vertices) * 12 for s in active)

    def transfer():
        arrays = results()
        batch = json.loads(report.read_text())
        metrics["fetches"] += len(batch["chunks"])
        metrics["bytes"] += sum(size for _, size in batch["chunks"])
        for key, _ in batch["chunks"]:
            metrics[key] += 1
        metrics["hits"] += batch["hits"]
        metrics["assembled"] += len(arrays)
        metrics["dense"] += batch["dense_bytes"]
        metrics["cache"] = batch["cache_bytes"]
        # The transfer and detached arrays coexist just before the mapping closes.
        live = resident() + metrics["cache"] + reader.cancel_offset + sum(a.nbytes for a in arrays)
        metrics["peak"] = max(metrics["peak"], live)
        return arrays

    def packing(holder, ranges):
        dense = sum(values.nbytes for values in ranges)
        before = resident()
        offsets = pack(holder, ranges)
        vertices = len(holder.data.vertices)
        metrics["packed"] += vertices
        # The new XYZ staging array and the resized mesh coexist during the write.
        live = max(before, resident()) + metrics["cache"] + dense + vertices * 12
        metrics["peak"] = max(metrics["peak"], live)
        return offsets

    monkeypatch.setattr(reader, "_results", transfer)
    monkeypatch.setattr(Holder, "pack_volume_data", staticmethod(packing))
    monkeypatch.setattr(ChannelStream, "apply_inputs", delivery)
    return metrics, requested


def crop(start):
    # Clip just inside two adjacent blocks to avoid touching the next block face.
    clip = np.diag([1 / 7.6, .25, .25, 1.])
    clip[0, 3] = -(start + 7.5) / 7.6
    return Frustum(clip)


def verify(stream, requested, reference, level="0"):
    packed = np.empty(3 * len(stream.holder.data.vertices), dtype="f4")
    stream.holder.data.vertices.foreach_get("co", packed)
    for channel in stream.channels:
        # Read the reference in storage order, independently of the worker and its caches.
        start = requested[channel][0]
        ix = channel.channel.data.ix
        peak = float(reference["0"][ix].max())
        raw = reference[level][ix, :, :, start:start + 16] if level == "0" else reference[level][ix]
        expected = raw.T.astype("f4") / peak
        assert channel.key[1] == level
        assert channel.shape == expected.shape
        assert channel.origin == (start, 0, 0)
        for node in channel.nodes:
            assert tuple(node.inputs["Grid Origin"].default_value) == requested[channel]
            assert tuple(node.inputs["Voxel Size"].default_value) == ((1.,) * 3 if level == "0" else (2.,) * 3)
            shape = tuple(node.inputs["Size " + axis].default_value for axis in "XYZ")
            assert shape == expected.shape
            offset = 3 * node.inputs["Vertex Offset"].default_value
            actual = packed[offset:offset + expected.size].reshape(shape, order="F")
            np.testing.assert_allclose(actual, expected)


@pytest.mark.parametrize("case, fetches, dense_count", [
    ("shared", (2, 1, 0), 1),       # One grid packed once, consumed by volume and surface.
    ("independent", (2, 1, 0), 1),  # Same channel in two slots, submitted together.
    ("overlap", (3, 0, 0), 2),      # Same channel with offset views, then swap views.
    ("channels", (2, 1, 0), 2),     # Two channels inside each physical chunk.
    ("holders", (2, 1, 0), 2),      # Identical requests across registrations.
])
def test_ram_baseline(image, case, fetches, dense_count, monkeypatch, tmp_path):
    reference = zarr.open_group(image, mode="r")
    model = micn.DatasetModel.from_file(image, resolution=0)
    first, second = model.channels
    for channel in model.channels:
        channel.viz.volume = True
        channel.viz.surface = channel.viz.labelmask = False
    if case == "shared":
        first.viz.surface = True
    if case in {"independent", "overlap"}:
        second.source = first.source.model_copy(update={"name": "Copy"})
    model.channels = [first] if case in {"shared", "holders"} else [first, second]
    datasets = [micn.Dataset(model) for _ in range(2 if case == "holders" else 1)]
    active = [handlers.stream_for_holder(ds.holder.object) for ds in datasets]
    # Check the measured consumers against the actual Blender instances.
    for ds, stream in zip(datasets, active, strict=True):
        nodes = {src.node for obj in ds.objects.values() for src in obj.sources.values()}
        assert nodes == {node for channel in stream.channels for node in channel.nodes}
    metrics, requested = start_probe(monkeypatch, tmp_path, active)
    for phase, start, reads, hits in zip(("cold", "pan", "warm"), (0, 8, 0), fetches, (0, 1, 2)):
        metrics.clear()
        metrics["stale"] = 0
        for stream in active:
            for index, channel in enumerate(stream.channels):
                x = 8 - start if index and case == "overlap" else start
                requested[channel] = (x, 0, 0)
                channel.view = crop(x)
            stream.refresh(interactive=False, budget=stream.last_budget)
            verify(stream, requested, reference)
        if phase == "cold":
            # Every required backing chunk was fetched once, including across holders.
            assert metrics["0/0.0.0.0"] == metrics["0/0.0.0.1"] == 1
        print(case, phase, dict(sorted(metrics.items())))
        assert metrics["fetches"] == reads
        assert metrics["bytes"] == reads * 384
        expected_hits = hits * dense_count
        if case == "holders":
            expected_hits = hits + 2
        if case == "overlap" and phase != "cold":
            expected_hits = 4
        assert metrics["hits"] == expected_hits
        assert metrics["assembled"] == dense_count
        assert metrics["dense"] == dense_count * 768
        assert metrics["packed"] == dense_count * 64
        assert metrics["cache"] == (768 if phase == "cold" and case != "overlap" else 1152)
        assert metrics["peak"] >= metrics["cache"] + metrics["dense"] * 2
        assert metrics["deliveries"] == 2
        assert metrics["stale"] == 0


def test_budget_selects_native_level(image):
    ds = micn.Dataset(image, resolution="dynamic")
    stream = handlers.stream_for_holder(ds.holder.object)
    reference = zarr.open_group(image, mode="r")
    requested = {ch: (0, 0, 0) for ch in stream.channels}
    # The full 24 × 4 × 3 fine view exceeds 4096 bytes. The native coarse view fits.
    stream.refresh(interactive=False, budget=4096)
    for channel in stream.channels:
        assert channel.step == (2, 2, 2)
    verify(stream, requested, reference, level="1")


def test_completed_view_superseded_before_commit(image, tmp_path, monkeypatch):
    ds = micn.Dataset(image, resolution=0)
    stream = handlers.stream_for_holder(ds.holder.object)
    metrics, requested = start_probe(monkeypatch, tmp_path, [stream])
    for channel in stream.channels:
        channel.view = crop(0)
        requested[channel] = (0, 0, 0)
    assert not stream.refresh(interactive=True, budget=stream.last_budget)
    # Wait for the worker to finish assembling the left crop without polling its reply.
    deadline = time.monotonic() + 30
    while not (tmp_path / "batch.json").exists():
        assert time.monotonic() < deadline
        time.sleep(.005)
    for channel in stream.channels:
        channel.view = crop(8)
        requested[channel] = (8, 0, 0)
    stream.refresh(interactive=False, budget=stream.last_budget)
    verify(stream, requested, zarr.open_group(image, mode="r"))
    assert metrics["deliveries"] == 2
    assert metrics["stale"] == 0
    assert stream.reader.buffer is None
