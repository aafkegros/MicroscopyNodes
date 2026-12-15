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
            assert node.inputs["Samples"].default_value == stream.samples
            assert node.inputs["Source"].default_value == "In RAM"
            assert node.node_tree == stream.nodes[0].node_tree
            assert node.node_tree.interface.items_tree["Source"].default_value == "VDB"
            assert any(n.bl_idname == "GeometryNodeImportVDB" for n in node.node_tree.nodes)
        assert stream.shape == (5, 5, 5)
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

    samples = db.create_mesh_object(name="Sample cube", collection=bpy.context.scene.collection)
    obj = db.create_mesh_object(name="Probe", collection=bpy.context.scene.collection)
    try:
        samples.data.vertices.add(125)
        db.store_named_attribute(samples, np.ones(125, dtype="f4"), "intensity",
                                 atype="FLOAT", domain="POINT")
        with TreeBuilder.geometry("Test import source", arrange="simple") as tree:
            source = ImportMicroscopyVolume(
                template_str=str(path), include=True, samples=samples,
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

    def request(frame):
        channel.refresh(None, frame, 1 << 20, 1., interactive=True)
        channel.ready_at = 0
        stream.pump()

    try:
        channel.refresh(None, 0, 1 << 20, 1., interactive=True)
        stream.pump()
        assert stream.reader.process is None  # debounce
        request(1)
        first = stream.reader.process
        request(1)
        assert stream.reader.process is first
        request(2)
        assert stream.reader.process is not first
        first.wait(timeout=5)
        worker = stream.reader.process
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
            actual = np.empty(expected.size, dtype="f4")
            channel.samples.data.attributes["intensity"].data.foreach_get("value", actual)
            np.testing.assert_allclose(actual, expected / (channel.scale or 1.))
        request(4)
        request(3)  # returning to the displayed frame must cancel the new request
        assert stream.reader.active is None and channel.pending is None
        assert channel.key[0] == 3
    finally:
        stream.close()
        if channel.samples:
            bpy.data.meshes.remove(channel.samples.data, do_unlink=True)
    assert worker.poll() is not None
