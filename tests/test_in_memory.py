from pathlib import Path

import bpy
import dask.array as da
import numpy as np
import pytest
from dask import delayed

from microscopynodes.blender_state.in_memory import _streams, stop_streams
from microscopynodes.io.multiscale import BlockCache, Frustum, Level, ViewBudgetExceeded, plan_view
from microscopynodes.ui.preferences import addon_preferences


def view(width, pixels):
    matrix = np.diag([2 / width, 2 / width, 2 / width, 1.])
    matrix[:3, 3] = -1
    return Frustum(matrix, (pixels, pixels))


def test_dask_reads_only_visible_blocks_and_caches():
    reads = []

    @delayed
    def read(i, n):
        reads.append(i)
        return np.full((1, n, 4, 4), i + 1, dtype="u2")

    parts = [da.from_delayed(read(i, n), shape=(1, n, 4, 4), dtype="u2")
             for i, n in enumerate((4, 3, 6))]
    level = Level("s0", da.concatenate(parts, axis=1), (1,)*3, (0,)*3, 192)
    cache = BlockCache()
    plan = plan_view([level], view(3, 30), 10000, 1)
    assert not reads
    for _ in range(2):
        data = plan.read(0, cache, 1024)
        assert data.shape == (4, 4, 4) and np.all(data == 1)
        assert data.flags.f_contiguous
    assert reads == [0]
    cache.trim(0)
    assert cache.nbytes == 0
    outside = view(3, 30)
    outside.clip[2, 3] = -10
    assert plan_view([level], outside, 10000, 1) is None
    assert reads == [0]


def test_level_selection_and_budget():
    levels = [Level(str(n), da.ones((1, n, n, n), chunks=(1, 4, 4, 4)),
                    (16/n,)*3, (0,)*3, 512) for n in (16, 8, 4)]
    assert plan_view(levels, view(16, 16), 1 << 20, 1).level.name == "16"
    assert plan_view(levels, view(16, 16), 1 << 20, 2).level.name == "8"
    assert plan_view(levels, view(16, 16), 4096, 1).level.name == "4"
    with pytest.raises(ViewBudgetExceeded):
        plan_view(levels, view(16, 16), 256, 1)


@pytest.mark.parametrize("volume,surface", [(True, False), (False, True), (True, True)])
def test_ram_import(monkeypatch, volume, surface):
    scene = bpy.context.scene
    prefs = addon_preferences()
    old = prefs.cache_option, prefs.ram_view, prefs.ram_pixel_ratio
    scene.MiN_reload = None
    scene.MiN_input_file = str(Path(__file__).parent / "test_data/5D_5cube.zarr")
    assert scene.MiN_enable_ui
    for ch in scene.MiN_channelList:
        ch.volume = volume and ch.ix == 0
        ch.surface = surface and ch.ix == 0
        ch.labelmask = False

    def no_export(*args, **kwargs):
        pytest.fail("In RAM should bypass local file generation")

    monkeypatch.setattr("microscopynodes.ui.ops.LocalFileProcess", no_export)
    monkeypatch.setattr("microscopynodes.io.volume.VolumeIO.export_ch", no_export)
    prefs.cache_option = "IN_RAM"
    prefs.ram_view = "NONE"
    try:
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        session = _streams[-1]
        stream, = session.channels
        assert len(stream.nodes) == int(volume) + int(surface)
        for node in stream.nodes:
            assert node.node_tree.name == "Import Multiscale Grid"
            assert node.inputs["Holder"].default_value == session.holder
            assert node.inputs["Vertex Offset"].default_value == 0
            assert not any(obj.name.startswith("MiN Samples ") for obj in scene.objects)
            assert node.inputs["Source"].default_value == "In RAM"
            assert node.node_tree == stream.nodes[0].node_tree
            assert node.node_tree.interface.items_tree["Source"].default_value == "VDB"
            assert any(n.bl_idname == "GeometryNodeImportVDB" for n in node.node_tree.nodes)
        assert stream.shape == (5, 5, 5)
        evaluated = session.holder.evaluated_get(bpy.context.evaluated_depsgraph_get())
        assert len(session.holder.data.vertices) == 42
        assert len(evaluated.data.vertices) == 1
        assert tuple(evaluated.dimensions) == (0., 0., 0.)
        for frame in (2, 4, 0):
            scene.frame_set(frame)
            assert stream.key[0] == frame
        assert scene.MiN_reload is None
    finally:
        stop_streams()
        prefs.cache_option, prefs.ram_view, prefs.ram_pixel_ratio = old


def test_channel_time_axis_order_and_level_translation():
    from microscopynodes.data_model import ChannelDataModel
    data = ChannelDataModel(dataset_resolution=0, ix=1, axes_order="zyx",
                            source_axes_order="zcyx", source="image.zarr", unit=1.)
    raw = np.zeros((3, 2, 4, 5), dtype=np.uint16)
    raw[1, 1, 2, 4] = 77
    data._source_array_cache = da.from_array(raw, chunks=(2, 1, 2, 2))
    reference = data.model_copy()
    data.affine = [[2., 0., 0., 5.], [0., 2., 0., 7.],
                   [0., 0., 3., 9.], [0., 0., 0., 1.]]
    level = Level.from_channel(data, reference)
    assert level.step == (2, 2, 3)
    assert level.offset == (5, 7, 9)
    plan = plan_view([level], None, 1 << 20, 1)
    np.testing.assert_array_equal(plan.read(0, BlockCache(), 0), raw[:, 1].T)


def test_switch_grid_source(tmp_path):
    import databpy as db
    import openvdb as vdb
    from nodebpy import TreeBuilder, geometry as g
    from microscopynodes.min_nodes.geo_nodes.utilities.import_microscopy_volume import ImportMicroscopyVolume

    path = tmp_path / "source.vdb"
    grid = vdb.FloatGrid()
    grid.name = "data"
    grid.copyFromArray(np.ones((3, 3, 3), dtype="f4"))
    vdb.write(str(path), grids=[grid])

    from microscopynodes.blender_objects.holder import Holder
    holder = Holder()
    holder.enable_packed_samples()
    samples = holder.object
    obj = db.create_mesh_object(name="Probe", collection=bpy.context.scene.collection)
    try:
        samples.data.vertices.add(41)
        db.store_named_attribute(samples, np.ones((42, 3), dtype="f4"), "position")
        with TreeBuilder.geometry("Test import source", arrange="simple") as tree:
            source = ImportMicroscopyVolume(
                template_str=str(path), include=True, holder=samples,
                size_x=5, size_y=5, size_z=5,
                channel_affine_matrix=g.CombineTransform().o.transform,
            )
            g.GridToMesh(grid=source.o.grid, threshold=0.5).o.mesh >> tree.outputs.geometry("Mesh")
        obj.modifiers.new("Probe", "NODES").node_group = tree.tree

        def vertex_count():
            deps = bpy.context.evaluated_depsgraph_get()
            return len(obj.evaluated_get(deps).data.vertices)

        menu = source.node.inputs["Source"]
        assert menu.default_value == "VDB"
        disk = vertex_count()
        menu.default_value = "In RAM"
        assert vertex_count() > disk > 0
        menu.default_value = "VDB"
        assert vertex_count() == disk
    finally:
        for item in (samples, obj):
            bpy.data.meshes.remove(item.data, do_unlink=True)


def test_async_preview_replaces_pending_reads():
    import time
    from microscopynodes.blender_state.in_memory import StreamingDataset
    from microscopynodes.file_to_array import dataset_options
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene = bpy.context.scene
    scene.MiN_input_file = str(Path(__file__).parent / "test_data/5D_5cube.zarr")
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix == 1
        ch.labelmask = False
    options = dataset_options(scene.MiN_input_file, scene.MiN_axes_order)
    model = parse_blender_ui()
    stream = StreamingDataset(bpy.context, model, options)
    channel, = stream.channels
    from microscopynodes.blender_objects.holder import Holder
    holder = Holder()
    holder.enable_packed_samples()
    stream.holder = holder.object

    def request(frame):
        channel.refresh(None, frame, 1 << 20, 1., interactive=True)
        channel.ready_at = 0
        stream.pump()

    try:
        # Cancellation during startup must keep the same interpreter.
        request(1)
        worker = stream.reader.process
        request(1)
        assert stream.reader.process is worker
        request(2)
        assert stream.reader.process is worker
        for frame in (2, 3):
            request(frame)
            _, _, plan = channel.pending
            deadline = time.monotonic() + 15
            while channel.pending:
                assert time.monotonic() < deadline
                stream.pump()
                time.sleep(.005)
            assert channel.key[0] == frame
            assert stream.reader.process is worker
            expected = plan.read(frame, BlockCache(), 0).ravel(order="F")
            actual = packed_values(stream.holder, channel)
            np.testing.assert_allclose(actual, expected / (channel.scale or 1.))
        # Cached frame 2 bypasses even a deliberately distant deadline.
        channel.refresh(None, 2, 1 << 20, 1., interactive=True)
        channel.ready_at = time.monotonic() + 60
        deadline = time.monotonic() + 5
        while channel.pending:
            assert time.monotonic() < deadline
            stream.pump()
            time.sleep(.005)
        assert channel.key[0] == 2

        # A miss waits. Returning to the displayed frame cancels it immediately.
        channel.refresh(None, 4, 1 << 20, 1., interactive=True)
        channel.ready_at = time.monotonic() + 60
        stream.pump()
        time.sleep(.05)
        stream.pump()
        assert stream.reader.active is not None
        request(2)
        assert stream.reader.active is None and channel.pending is None
        assert channel.key[0] == 2
        deadline = time.monotonic() + 5
        while stream.reader.buffer is not None:
            assert time.monotonic() < deadline
            stream.pump()
            time.sleep(.005)
        assert stream.reader.process is worker
    finally:
        stream.close()
        bpy.data.meshes.remove(stream.holder.data, do_unlink=True)
    assert worker.poll() is not None


def packed_values(holder, channel):
    import databpy as db
    xyz = db.named_attribute(holder, "position")
    return xyz[channel.vertex_offset:].reshape(-1)[:int(np.prod(channel.shape))]


def test_holder_keeps_other_channels_and_transform_on_resize():
    import databpy as db
    from microscopynodes.blender_objects.holder import Holder

    scene = bpy.context.scene
    prefs = addon_preferences()
    old = prefs.cache_option, prefs.ram_view
    scene.MiN_reload = None
    scene.MiN_input_file = str(Path(__file__).parent / "test_data/5D_5cube.zarr")
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix < 2
        ch.labelmask = False
    prefs.cache_option, prefs.ram_view = "IN_RAM", "NONE"
    try:
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        session = _streams[-1]
        holder = session.holder
        a, b = session.channels
        transform = Holder.SCENE_IMPORT_TRANSFORM_ATTRIBUTE
        expected = tuple(holder[transform])
        assert transform not in holder.data.attributes
        assert (a.vertex_offset, b.vertex_offset) == (0, 42)
        before = packed_values(holder, b).copy()
        assert before.max() > 0
        # Simulate one async result arriving while the other channel stays live.
        a.apply((), None, None)
        session.store_samples()
        assert b.vertex_offset == 1
        assert all(n.inputs["Vertex Offset"].default_value == 1 for n in b.nodes)
        np.testing.assert_array_equal(packed_values(holder, b), before)
        b.apply((), None, None)
        session.store_samples()
        assert len(holder.data.vertices) == 2
        np.testing.assert_allclose(holder[transform], expected)
        scene.frame_set(2)
        assert len(holder.data.vertices) == 84
        assert b.vertex_offset == 42
        np.testing.assert_allclose(holder[transform], expected)
        # Extreme coordinates must not affect bounds, even for signed intensities.
        a.values = np.linspace(-1.e6, 1.e6, 125, dtype="f4")
        session.store_samples()
        np.testing.assert_array_equal(packed_values(holder, a), np.linspace(-1.e6, 1.e6, 125, dtype="f4"))
        evaluated = holder.evaluated_get(bpy.context.evaluated_depsgraph_get())
        np.testing.assert_array_equal(np.array(evaluated.bound_box), np.zeros((8, 3)))
        surface = next(obj for obj in holder.children if obj.name.startswith("surface"))
        assert len(surface.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices) > 0
    finally:
        stop_streams()
        prefs.cache_option, prefs.ram_view = old


def assert_segment_released(name):
    from multiprocessing.shared_memory import SharedMemory

    with pytest.raises(FileNotFoundError):
        SharedMemory(name=name, track=False).close()


def test_shared_preview_commits_one_complete_batch(monkeypatch):
    import time
    import databpy as db

    scene = bpy.context.scene
    prefs = addon_preferences()
    old = prefs.cache_option, prefs.ram_view
    scene.MiN_reload = None
    scene.MiN_input_file = str(Path(__file__).parent / "test_data/5D_5cube.zarr")
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix < 2
        ch.labelmask = False
    prefs.cache_option, prefs.ram_view = "IN_RAM", "NONE"
    try:
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        session = _streams[-1]
        a, b = session.channels
        before = db.named_attribute(session.holder, "position").copy()
        writes = []
        store = session.store_samples

        def commit():
            writes.append((a.key, b.key))
            store()

        monkeypatch.setattr(session, "store_samples", commit)

        def request(frame):
            for channel in session.channels:
                channel.refresh(None, frame, 1 << 20, 1., interactive=True)
                channel.ready_at = 0

        def finish():
            deadline = time.monotonic() + 15
            while session.reader.active is not None:
                assert time.monotonic() < deadline
                session.pump()
                time.sleep(.005)

        request(3)
        session.pump()
        stale = session.reader.buffer.name
        session.pump()
        request(4)
        plans = [ch.pending[2] for ch in session.channels]
        session.pump()
        deadline = time.monotonic() + 5
        while session.reader.discard_until is not None:
            assert time.monotonic() < deadline
            session.pump()
            time.sleep(.005)
        assert session.reader.buffer.name != stale
        assert not writes
        np.testing.assert_array_equal(db.named_attribute(session.holder, "position"), before)
        current = session.reader.buffer.name
        finish()
        session.reader.reap()
        assert_segment_released(stale)
        assert_segment_released(current)
        assert writes == [(a.key, b.key)]
        for ch, plan in zip(session.channels, plans):
            assert ch.key[0] == 4
            expected = plan.read(4, BlockCache(), 0).ravel(order="F")
            np.testing.assert_array_equal(packed_values(session.holder, ch), expected / ch.scale)

        # Fail after the worker has already filled the first channel's range.
        displayed = db.named_attribute(session.holder, "position").copy()
        request(2)
        key, budget, plan = b.pending
        b.pending = ((999, *key[1:]), budget, plan)
        session.pump()
        failed = session.reader.buffer.name
        with pytest.raises(RuntimeError, match="(?i)(index|bounds)"):
            finish()
        assert session.reader.buffer is None
        assert_segment_released(failed)
        assert len(writes) == 1
        np.testing.assert_array_equal(db.named_attribute(session.holder, "position"), displayed)
    finally:
        stop_streams()
        prefs.cache_option, prefs.ram_view = old


def test_stalled_cancellation_releases_buffer():
    import time
    from microscopynodes.io.preview_process import PreviewProcess

    reader = PreviewProcess()
    level = Level("s0", da.zeros((1, 2, 2, 2)), (1,)*3, (0,)*3, 32,
                  dict(source="unused.zarr", path="s0", axes="txyz", channel=0))
    plan = plan_view([level], None, 1 << 20, 1.)
    try:
        reader.start(object(), [(plan, 0, 0)], ready_at=time.monotonic() + 60)
        process = reader.process
        name = reader.buffer.name
        reader.supersede()
        reader.discard_until = time.monotonic() - 1
        assert reader.drain()
        assert reader.active is reader.buffer is reader.process is None
        process.wait(timeout=5)
        assert_segment_released(name)
    finally:
        reader.close()


def test_joint_reads_interleave_channels_skip_hits_and_bound_tasks(monkeypatch):
    from microscopynodes.io import multiscale as ms

    calls = []
    actual = ms.dask.compute

    def track(*tasks, **kwargs):
        result = actual(*tasks, **kwargs)
        calls.append([int(block[0, 0, 0]) for block in result])
        return result

    monkeypatch.setattr(ms.dask, "compute", track)
    reads = []
    for channel, length in enumerate((21, 17, 7)):
        raw = np.arange(length, dtype="u2") + channel * 100
        array = da.from_array(raw.reshape(1, length, 1, 1), chunks=(1, 1, 1, 1))
        level = Level("s0", array, (1,)*3, (0,)*3, 2)
        blocks = tuple((i, 0, 0) for i in range(length) if i != 3)
        plan = ms.Plan(level, (0, 0, 0), (length, 1, 1), blocks, 0.)
        cache = BlockCache()
        cache.store(("s0", 0, (1, 0, 0)), np.full((1,)*3, -1., dtype="f4"), 1024)
        reads.append((plan, 0, cache, 1024, np.zeros((length, 1, 1), dtype="f4")))

    assert not ms.read_plans(reads, cancelled=lambda: bool(calls))
    assert len(calls) == 1 and len(calls[0]) == 32
    assert calls[0][:6] == [0, 100, 200, 2, 102, 202]
    assert ms.read_plans(reads)
    assert list(map(len, calls)) == [32, 7]
    assert ms.read_plans(reads)
    assert len(calls) == 2
    for channel, (_, _, _, _, values) in enumerate(reads):
        expected = np.arange(len(values)) + channel * 100
        expected[1], expected[3] = -1, 0
        np.testing.assert_array_equal(values.ravel(), expected)


@pytest.mark.parametrize("channels", [1, 2, 4, 8])
def test_preview_concurrency_is_shared_across_channels(channels):
    from microscopynodes.io.preview_worker import worker_limit

    for source, expected in (("https://example.org/a.zarr", 16), ("s3://bucket/a.zarr", 16),
                             ("/data/a.zarr", 4)):
        jobs = [{"channel": i, "source": source} for i in range(channels)]
        assert worker_limit(jobs) == expected


def test_single_channel_zarr_without_channel_axis(tmp_path):
    import time
    import zarr
    from microscopynodes.data_model import ChannelDataModel
    from microscopynodes.io.preview_process import PreviewProcess

    path = tmp_path / "single.zarr"
    values = np.arange(7 * 9 * 13, dtype="u2").reshape(7, 9, 13)
    zarr.open_group(str(path), mode="w").create_array("s0", data=values, chunks=(3, 4, 5))
    data = ChannelDataModel(dataset_resolution=0, ix=0, axes_order="zyx",
                            source=str(path), internal_path="s0", unit=1.)
    level = Level.from_channel(data, data)
    plan = plan_view([level], None, 1 << 20, 1.)
    reader = PreviewProcess()
    try:
        reader.start(object(), [(plan, 0, 1 << 16)])
        deadline = time.monotonic() + 10
        result = None
        while result is None:
            assert time.monotonic() < deadline
            result = reader.poll()
            time.sleep(.005)
        np.testing.assert_array_equal(result[0], values.T)
    finally:
        reader.close()
