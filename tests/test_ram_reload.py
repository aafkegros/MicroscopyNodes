from pathlib import Path

import bpy
import numpy as np
import pytest

from microscopynodes.blender_state import Dataset
from microscopynodes.blender_state.streams import _streams, stop_streams
from microscopynodes.ui.preferences import addon_preferences


@pytest.fixture
def reload_scene(tmp_path):
    scene = bpy.context.scene
    prefs = addon_preferences()
    old = scene.MiN_cache_option, scene.MiN_cache_path, prefs.ram_view
    scene.MiN_reload = None
    scene.MiN_load_with_mask = False
    scene.MiN_cache_option, scene.MiN_cache_path, prefs.ram_view = "IN_RAM", str(tmp_path), "NONE"
    scene.MiN_input_file = str(Path(__file__).parent / "test_data/5D_5cube.zarr")
    for ch in scene.MiN_channelList:
        ch.volume = ch.surface = ch.ix == 0
        ch.labelmask = False
    try:
        yield scene, prefs
    finally:
        stop_streams()
        scene.MiN_reload = None
        scene.MiN_update_data = scene.MiN_update_settings = True
        scene.MiN_cache_option, scene.MiN_cache_path, prefs.ram_view = old


def nodes_for(holder):
    dataset = Dataset(holder=holder)
    return [obj.node_group.nodes["IMPORT_ch_id0"] for obj in (dataset.volume, dataset.surface)]


@pytest.mark.parametrize("settings", [False, True])
def test_reload_roundtrip(reload_scene, settings):
    scene, prefs = reload_scene
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    holder = scene.MiN_reload
    children = set(holder.children)
    nodes = nodes_for(holder)
    assert len(_streams) == 1
    scene.MiN_update_settings = settings
    holder.rotation_euler.z = .4
    old = _streams[0]
    channel, = old.channels
    channel.plan(None, 3, 64 << 20)
    old.pump()
    process = old.reader.process
    assert process is not None
    scene.MiN_selected_array_option = "1"
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    assert _streams[0].reader.process is process and process.poll() is None
    assert len(_streams) == 1 and _streams[0] is not old
    assert _streams[0].channels[0].key[1] == "s1"
    assert len(holder.data.vertices) == 9
    for node in nodes:
        assert node.inputs["Scale Mode"].default_value == "Static Scale"
        assert node.inputs["scale"].default_value == 1
    for storage in ("PATH", "TEMPORARY", "IN_RAM"):
        scene.MiN_cache_option = storage
        scene.MiN_selected_array_option = "DYNAMIC" if storage == "IN_RAM" else "0"
        assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
        assert scene.MiN_reload == holder and set(holder.children) == children
        assert nodes_for(holder) == nodes
        ram = storage == "IN_RAM"
        assert bool(holder.get("_MiN_packed_volume_data")) == ram
        assert len(_streams) == int(ram)
        if not ram:
            assert process.poll() is not None
        assert len(holder.data.vertices) == (42 if ram else 1)
        assert ("scene import transform" in holder.data.attributes) != ram
        for node in nodes:
            assert node.inputs["Holder"].default_value == holder
            assert node.inputs["Source"].default_value == ("In RAM" if ram else "VDB")
            assert node.inputs["Scale Mode"].default_value == ("Multiscale" if ram else "Static Scale")
            assert node.inputs["Scale Mode"].hide != ram
            if storage == "PATH":
                assert node.inputs["cache_dir"].default_value == scene.MiN_cache_path
            if storage == "TEMPORARY":
                assert node.inputs["cache_dir"].default_value != scene.MiN_cache_path
        scene.frame_set(2)
        if ram:
            assert _streams[0].channels[0].key[:2] == (2, "s0")
        if not settings:
            assert holder.rotation_euler.z == pytest.approx(.4)
        deps = bpy.context.evaluated_depsgraph_get()
        dataset = Dataset(holder=holder)
        assert len(dataset.surface.object.evaluated_get(deps).data.vertices) > 0
        assert min(dataset.volume.object.evaluated_get(deps).dimensions) > 0


@pytest.mark.parametrize("start", ["PATH", "IN_RAM"])
def test_settings_only_keeps_data(reload_scene, monkeypatch, start):
    scene, prefs = reload_scene
    scene.MiN_cache_option = start
    scene.MiN_selected_array_option = "1"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    holder = scene.MiN_reload
    streams = list(_streams)
    nodes = nodes_for(holder)
    before = [tuple(n.inputs[k].default_value for k in ("Scale Mode", "Source", "scale", "cache_dir"))
              for n in nodes]
    positions = np.array([v.co[:] for v in holder.data.vertices])

    def unexpected(*args, **kwargs):
        pytest.fail("A settings reload must not request or generate new data")

    monkeypatch.setattr("microscopynodes.blender_state.import_pipeline.LocalFileProcess", unexpected)
    monkeypatch.setattr("microscopynodes.blender_state.import_pipeline.generate_local_files", unexpected)
    monkeypatch.setattr("microscopynodes.blender_state.in_memory.StreamingDataset.__init__", unexpected)
    monkeypatch.setattr("microscopynodes.blender_state.import_pipeline.resolve_cache", unexpected)
    scene.MiN_update_data = False
    scene.MiN_cache_option = "WITH_PROJECT" if start == "IN_RAM" else "IN_RAM"
    scene.MiN_selected_array_option = "0" if start == "IN_RAM" else "DYNAMIC"
    ch = scene.MiN_channelList[0]
    ch.emission = not ch.emission
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    assert _streams == streams and scene.MiN_reload == holder
    assert before == [tuple(n.inputs[k].default_value for k in ("Scale Mode", "Source", "scale", "cache_dir"))
                      for n in nodes]
    np.testing.assert_array_equal(positions, [v.co[:] for v in holder.data.vertices])
    mat = Dataset(holder=holder).volume.object.data.materials[0]
    shader = mat.node_tree.nodes["[microscopy_shading_ch_id0]"]
    assert shader.inputs["Emission / Scattering"].default_value == float(not ch.emission)


def test_reload_channels_and_two_holders(reload_scene):
    scene, prefs = reload_scene
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    first = scene.MiN_reload
    scene.MiN_reload = None
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    second = scene.MiN_reload
    assert first != second
    other = _streams[-1]
    scene.MiN_reload = first
    scene.MiN_update_settings = False
    scene.MiN_channelList[0].volume = scene.MiN_channelList[0].surface = False
    scene.MiN_channelList[1].surface = True
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    assert len(_streams) == 2 and other in _streams
    new = next(stream for stream in _streams if stream.holder == first)
    ch, = new.channels
    assert ch.channel.data.ix == 1
    assert ch.nodes[0].inputs["Holder"].default_value == first
    assert all(n.get("_MiN_unloaded") for n in nodes_for(first))
    scene.MiN_cache_option = "PATH"
    scene.MiN_selected_array_option = "1"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    assert _streams == [other]
    scene.frame_set(2)
    assert other.channels[0].key[:2] == (2, "s0")


def test_failed_replacement_preserves_current_reader(reload_scene, monkeypatch):
    scene, _ = reload_scene
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    old, = _streams
    scene.MiN_selected_array_option = "1"

    def fail(*args):
        raise ValueError("simulated source failure")

    with monkeypatch.context() as patch:
        patch.setattr("microscopynodes.blender_state.streams.pool.read_sync", fail)
        with pytest.raises(RuntimeError, match="simulated source failure"):
            bpy.ops.microscopynodes.load()
    assert _streams == [old]
    assert len(old.holder.data.vertices) == 42
    scene.frame_set(3)
    assert old.channels[0].key[:2] == (3, "s0")
    assert "simulated source failure" in scene.MiN_progress_str
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    assert "simulated source failure" not in scene.MiN_progress_str


def test_reload_new_path_and_new_representation(reload_scene, tmp_path):
    import tifffile

    scene, prefs = reload_scene
    scene.MiN_channelList[0].surface = False
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    holder = scene.MiN_reload
    scene.MiN_update_settings = False
    path = tmp_path / "replacement.tif"
    tifffile.imwrite(path, np.arange(6*7*8, dtype="u2").reshape(6, 7, 8),
                     photometric="minisblack", metadata={"axes": "ZYX"})
    scene.MiN_input_file = str(path)
    assert scene.MiN_reload == holder
    scene.MiN_channelList[0].surface = True
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    assert scene.MiN_reload == holder
    assert Dataset(holder=holder).surface.object.parent == holder
    assert len(_streams) == 1 and _streams[0].channels[0].shape == (8, 7, 6)
    for node in nodes_for(holder):
        assert node.inputs["original_path"].default_value == str(path)
        assert node.inputs["Holder"].default_value == holder


def test_visible_reload_only_for_file_cache(reload_scene, monkeypatch):
    from microscopynodes.ui import gui_to_data_model
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene, prefs = reload_scene
    scene.MiN_cache_option = "PATH"
    scene.MiN_selected_array_option = "1"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    scene.MiN_load_with_mask = True
    try:
        model = parse_blender_ui()
        assert model.channels[0].data.mask.any()
        assert model.channels[0].force_remaking_files

        # A checked file-cache option can remain set while hidden in RAM mode.
        scene.MiN_cache_option = "IN_RAM"
        scene.MiN_selected_array_option = "DYNAMIC"
        monkeypatch.setattr(gui_to_data_model, "infer_visibility",
                            lambda self: pytest.fail("RAM reload requested a mask"))
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        current, = _streams
        assert current.channels[0].shape == (5, 5, 5)
    finally:
        scene.MiN_load_with_mask = False


def test_storage_follows_reload_holder(reload_scene, tmp_path):
    from microscopynodes.file_to_array import rescale_dataset
    from microscopynodes.data_model import DatasetModel
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene, prefs = reload_scene
    assert not hasattr(prefs, "cache_option") and not hasattr(prefs, "cache_path")
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    ram = scene.MiN_reload
    scene.MiN_reload = None
    scene.MiN_cache_option = "PATH"
    scene.MiN_cache_path = str(tmp_path)
    model = DatasetModel.model_validate_json(parse_blender_ui().model_dump_json())
    assert model.cache_option == "PATH" and model.cache_path == str(tmp_path)
    from microscopynodes.blender_state.import_pipeline import build_request
    batch = build_request(model).model
    batch.channels[0].products["grid"].constructors = [{"template_str": "old.vdb"}]
    resized = rescale_dataset(model, (2, 2, 1))
    assert not build_request(resized).model.channels[0].products["grid"].constructors
    assert (resized.cache_option, resized.cache_path) == ("PATH", str(tmp_path))
    assert Path(batch.channels[0].cache_path).parent == tmp_path
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    disk = scene.MiN_reload
    assert disk != ram
    scene.MiN_cache_path = str(tmp_path / "uncommitted")
    scene.MiN_cache_option = "TEMPORARY"
    scene.MiN_update_data = False
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    scene.MiN_reload = ram
    assert scene.MiN_cache_option == "IN_RAM"
    assert scene.MiN_selected_array_option == "DYNAMIC"
    scene.MiN_reload = disk
    assert scene.MiN_cache_option == "PATH"
    assert scene.MiN_cache_path == str(tmp_path)
    assert scene.MiN_selected_array_option == "2"
    scene.MiN_update_data = True
    scene.MiN_cache_option = "TEMPORARY"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    scene.MiN_reload = ram
    scene.MiN_reload = disk
    assert scene.MiN_cache_option == "TEMPORARY"


@pytest.mark.parametrize("scale, expected", [("DYNAMIC", "s0"), ("1", "s1")])
def test_dataset_builds_reader_from_model(reload_scene, monkeypatch, scale, expected):
    from microscopynodes.data_model import DatasetModel
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene, _ = reload_scene
    scene.MiN_selected_array_option = scale
    model = DatasetModel.model_validate_json(parse_blender_ui().model_dump_json())
    # A caller can apply a saved model after the panel has moved on.
    scene.MiN_cache_option = "TEMPORARY"
    scene.MiN_input_file = ""
    monkeypatch.setattr("microscopynodes.blender_state.import_pipeline.generate_local_files",
                        lambda model: pytest.fail("RAM model requested file generation"))
    dataset = Dataset(dataset_model=model)
    assert not hasattr(model.channels[0], "generated")
    stream, = _streams
    assert stream.holder == dataset.holder.object
    assert stream.channels[0].key[1] == expected
    assert stream.channels[0].mode == ("Multiscale" if scale == "DYNAMIC" else "Static Scale")


def test_reselect_holder_fills_source_and_static_scale(reload_scene, tmp_path):
    import tifffile

    scene, _ = reload_scene
    source = scene.MiN_input_file
    scene.MiN_selected_array_option = "1"
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    holder = scene.MiN_reload
    scene.MiN_reload = None
    scene.MiN_cache_option = "TEMPORARY"
    path = tmp_path / "other.tif"
    tifffile.imwrite(path, np.ones((5, 6, 7), dtype="u1"), photometric="minisblack")
    scene.MiN_input_file = str(path)
    scene.MiN_reload = holder
    assert scene.MiN_input_file == source
    assert scene.MiN_cache_option == "IN_RAM"
    assert scene.MiN_selected_array_option == "1"
    assert len(_streams) == 1 and _streams[0].holder == holder


def test_complete_file_cache_skips_export(reload_scene, monkeypatch):
    from microscopynodes.io.generate import generate_local_files
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene, _ = reload_scene
    scene.MiN_cache_option = "PATH"
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}

    def unexpected(*args, **kwargs):
        pytest.fail("A complete cache should not launch an export or scan intensities")

    monkeypatch.setattr("microscopynodes.blender_state.import_pipeline.LocalFileProcess", unexpected)
    monkeypatch.setattr("microscopynodes.io.volume.VolumeIO.get_data_range", unexpected)
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    from microscopynodes.blender_state.import_pipeline import build_request
    model = build_request(parse_blender_ui()).model
    model.channels[0].force_remaking_files = True
    assert generate_local_files(model, cached_only=True) is None
    model.channels[0].force_remaking_files = False
    next(Path(scene.MiN_cache_path).rglob("*.npz")).unlink()
    assert generate_local_files(model, cached_only=True) is None


def test_first_read_is_staged_until_attachment(reload_scene, monkeypatch):
    import time
    from microscopynodes.blender_state.in_memory import StreamingDataset
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene, _ = reload_scene
    scene.frame_set(0)
    model = parse_blender_ui()
    stream = StreamingDataset(bpy.context, model)
    stream.begin_load(None, model)
    deadline = time.monotonic() + 30
    while not stream.refresh():
        assert time.monotonic() < deadline
        time.sleep(.005)
    assert scene.MiN_reload is None and not _streams
    assert stream.channels[0].values is not None

    with monkeypatch.context() as patch:
        patch.setattr("microscopynodes.blender_state.streams.pool.read_sync",
                      lambda *args: pytest.fail("Re-read the staged volume"))
        dataset = Dataset()
        dataset.set_state(model, pending_stream=stream)
    bpy.context.view_layer.update()
    assert _streams == [stream] and stream.holder == dataset.holder.object
    assert scene.MiN_reload is None
    np.testing.assert_allclose(stream.holder.matrix_world, stream.placement, atol=1e-6)
    assert stream.channels[0].values is None
    scene.frame_set(2)
    assert stream.channels[0].key[0] == 2


def test_cancel_pending_ram_load(reload_scene):
    from microscopynodes.blender_state.in_memory import StreamingDataset
    from microscopynodes.blender_state.streams import pool
    from microscopynodes.ui.gui_to_data_model import parse_blender_ui

    scene, _ = reload_scene
    model = parse_blender_ui()
    stream = StreamingDataset(bpy.context, model)
    stream.begin_load(None, model)
    assert stream.channels[0].pending[2].level.name == "s0"
    assert pool.owner is stream and not _streams
    stream.cancel_load()
    assert pool.owner is None and scene.MiN_reload is None

    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    old, = _streams
    model = parse_blender_ui()
    stream = StreamingDataset(bpy.context, model)
    stream.begin_load(old.holder, model)
    assert stream.channels[0].pending[2].level.name == "s0"
    assert pool.owner is stream
    process = pool.reader.process
    stream.cancel_load()
    assert pool.owner is None and pool.reader.process is process
    assert _streams == [old] and scene.MiN_reload == old.holder


def test_automatic_culling_still_and_animation(reload_scene, tmp_path, monkeypatch):
    from mathutils import Matrix, Vector

    scene, prefs = reload_scene
    prefs.ram_view = "AUTO"
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    stream, = _streams
    channel, = stream.channels
    transform = stream.holder.matrix_world @ Matrix(channel.channel.data.affine)
    unit = transform.to_scale().x
    camera = bpy.data.cameras.new("Culling test")
    obj = bpy.data.objects.new(camera.name, camera)
    scene.collection.objects.link(obj)
    previous_camera, previous_frame = scene.camera, scene.frame_current
    scene.camera = obj
    camera.type = 'ORTHO'
    camera.ortho_scale = 10 * unit
    camera.clip_start, camera.clip_end = .01 * unit, 100 * unit
    for frame, x in [(1, 1), (2, 50), (3, 1)]:
        obj.location = transform @ Vector((x, 1, 20))
        obj.keyframe_insert(data_path="location", frame=frame)

    rendered = []

    def capture(scene, *_):
        rendered.append((scene.frame_current, channel.key and channel.key[0], channel.pending))

    bpy.app.handlers.render_post.append(capture)
    try:
        monkeypatch.setattr(scene, "frame_start", 1)
        monkeypatch.setattr(scene, "frame_end", 3)
        monkeypatch.setattr(scene.render, "engine", "CYCLES")
        monkeypatch.setattr(scene.cycles, "samples", 1)
        monkeypatch.setattr(scene.render, "resolution_x", 64)
        monkeypatch.setattr(scene.render, "resolution_y", 48)
        monkeypatch.setattr(scene.render, "resolution_percentage", 50)
        monkeypatch.setattr(scene.render, "filepath", str(tmp_path / "frame-"))
        scene.frame_set(2)
        assert channel.key
        bpy.ops.render.render()
        bpy.ops.render.render(animation=True)
        # Camera points away at frame 2, including the still with no frame change.
        assert rendered == [(2, (), None), (1, 1, None),
                            (2, (), None), (3, 3, None)]
        from microscopynodes.handle_blender_structs.keyframe_handling import REQUESTED_PATH
        curve = stream.holder.animation_data.action.fcurve_ensure_for_datablock(
            stream.holder, data_path=REQUESTED_PATH)
        curve.keyframe_points.insert(3, 1)
        scene.frame_set(3)
        bpy.ops.render.render()
        assert rendered[-1] == (3, 1, None)

        # Viewport visibility and render visibility are independent.
        dataset = Dataset(holder=stream.holder)
        volume, surface = dataset.volume.object, dataset.surface.object
        volume.hide_set(True)
        surface.hide_viewport = True
        scene.frame_set(3)
        assert channel.key == () and stream.last_budget == 0
        surface.hide_render = True
        bpy.ops.render.render()
        assert rendered[-1] == (3, 1, None)  # Volume still renders.
        volume.hide_render = True
        surface.hide_viewport = False
        scene.frame_set(3)
        assert channel.key and stream.last_budget > 0  # Surface still visible.
        bpy.ops.render.render()
        assert rendered[-1] == (3, (), None)
    finally:
        bpy.app.handlers.render_post.remove(capture)
        scene.camera = previous_camera
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.cameras.remove(camera)
        scene.frame_set(previous_frame)


def test_ram_slice_cube_tracks_dataset_and_reload(reload_scene, monkeypatch):
    from math import pi

    scene, prefs = reload_scene
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    stream, = _streams
    channel, = stream.channels
    assert len(channel.nodes) == 2  # Volume and surface share this read.
    cube = Dataset(holder=stream.holder).slicecube.object
    stream.holder.rotation_euler.z = .3
    stream.holder.location.x += 3
    # Place the small slice cube at the center of voxel (1, 1, 1).
    cube.location = (1.5, 1.5, 1.5)
    cube.scale = (.2, .2, .2)
    stream.refresh(interactive=False)
    assert channel.shape == (5, 5, 5)

    prefs.ram_slice_cube = True
    stream.refresh(interactive=False)
    assert channel.key[2] == ((1, 0, 1),)
    cube.location.x = 3.5
    stream.refresh(interactive=False)
    assert channel.key[2] == ((3, 0, 1),)
    cube.scale.x = 1.1
    stream.refresh(interactive=False)
    assert channel.shape == (3, 2, 1)
    cube.rotation_euler.z = pi / 2
    stream.refresh(interactive=False)
    assert channel.shape == (1, 4, 1)

    scene.MiN_update_data = True
    scene.MiN_update_settings = False
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    stream, = _streams
    channel, = stream.channels
    assert channel.shape == (1, 4, 1)
    cube.location.x = 100
    stream.refresh(interactive=False)
    assert channel.key == ()
    prefs.ram_slice_cube = False
    stream.refresh(interactive=False)
    assert channel.shape == (5, 5, 5)


def test_retimed_holder_roundtrip(reload_scene):
    from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot
    from microscopynodes.handle_blender_structs.keyframe_handling import (
        REQUESTED_FRAME, holder_frame_socket,
    )

    scene, _ = reload_scene
    scene.frame_set(0)
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    holder = scene.MiN_reload
    bag = animdata_get_channelbag_for_assigned_slot(holder.animation_data)
    path = f'["{REQUESTED_FRAME}"]'
    curve = bag.fcurves.find(path)
    curve.keyframe_points[-1].co.x = 8
    curve.update()
    for storage in ("IN_RAM", "PATH", "IN_RAM"):
        if storage != scene.MiN_cache_option:
            scene.MiN_cache_option = storage
            assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
        ram = storage == "IN_RAM"
        assert curve.data_path == path
        driver = holder.animation_data.drivers.find(holder_frame_socket(holder)[1].path_from_id("value"))
        assert (driver is None) == ram
        assert curve.keyframe_points[-1].co.x == 8
        scene.frame_set(0)
        scene.frame_set(6)
        assert holder_frame_socket(holder)[1].value == 3
        if ram:
            assert holder[REQUESTED_FRAME] == 3
            assert _streams[0].channels[0].key[0] == 3


def test_cached_frame_reversal(reload_scene, monkeypatch):
    import time
    import databpy as db
    from microscopynodes.blender_objects.holder import Holder
    from microscopynodes.blender_state.streams import _frame_changed
    from microscopynodes.handle_blender_structs.keyframe_handling import holder_frame_socket

    scene, _ = reload_scene
    scene.frame_set(0)
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    stream, = _streams
    channel, = stream.channels
    holder = stream.holder
    # Drive the viewport timer path instead of background synchronous reads.
    bpy.app.handlers.frame_change_post.remove(_frame_changed)

    def visit(frame):
        scene.frame_set(frame)
        deadline = time.monotonic() + 30
        while True:
            stream.refresh(interactive=True)
            if channel.pending is None:
                return db.named_attribute(holder, "position").copy()
            assert time.monotonic() < deadline
            time.sleep(.005)

    first = visit(1)
    second = visit(2)
    assert not np.array_equal(first, second)
    scene.frame_set(3)
    stream.refresh(interactive=True)
    assert channel.pending
    assert holder_frame_socket(holder)[1].value == 2

    def interrupted(*args):
        raise RuntimeError("interrupted mesh write")

    with monkeypatch.context() as patch:
        patch.setattr(Holder, "pack_volume_data", staticmethod(interrupted))
        with pytest.raises(RuntimeError, match="interrupted mesh write"):
            visit(1)
    assert holder_frame_socket(holder)[1].value == 2
    stream.refresh(interactive=True)
    assert holder_frame_socket(holder)[1].value == 1
    np.testing.assert_array_equal(db.named_attribute(holder, "position"), first)


def test_gn_switches_share_reads_and_budget(reload_scene, monkeypatch):
    from microscopynodes.blender_state.streams import _refresh_scene, pool

    scene, prefs = reload_scene
    monkeypatch.setattr(prefs, "ram_limit_mib", 64)
    scene.frame_set(0)
    scene.MiN_channelList[1].volume = True
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    stream, = _streams
    a, b = stream.channels
    dataset = Dataset(holder=stream.holder)
    assert stream.last_budget == 32 << 20

    def switch(obj, channel, enabled):
        obj.import_node(channel.channel).inputs["Include"].default_value = enabled
        obj.object.update_tag()
        _refresh_scene(scene)

    switch(dataset.volume, a, False)
    assert a.key and b.key  # Surface still needs the first channel.
    switch(dataset.surface, a, False)
    assert a.key == () and b.key and stream.last_budget == 64 << 20
    assert pool.limits[stream.registration] == {1: 16 << 20}
    worker = pool.reader.process
    assert worker is not None
    reads = []
    read = pool.read_sync

    def track(client, batch):
        reads.extend(plan.level.source["channel"] for plan, _, _ in batch)
        return read(client, batch)

    monkeypatch.setattr(pool, "read_sync", track)
    scene.frame_set(1)
    assert reads == [1]
    assert a.key == () and b.key[0] == 1
    switch(dataset.volume, b, False)
    assert a.key == b.key == () and stream.last_budget == 0
    assert not pool.limits[stream.registration]
    switch(dataset.surface, a, True)
    assert a.key[0] == 1 and b.key == () and stream.last_budget == 64 << 20
    switch(dataset.volume, b, True)
    assert b.key[0] == 1 and stream.last_budget == 32 << 20
    assert pool.reader.process is worker


def test_culled_dataset_releases_its_budget(reload_scene, monkeypatch):
    from mathutils import Matrix
    from microscopynodes.blender_state import in_memory, streams

    scene, prefs = reload_scene
    monkeypatch.setattr(prefs, "ram_limit_mib", 64)
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    for _ in range(2):
        scene.MiN_reload = None
        assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    a, b = _streams
    transform = a.holder.matrix_world @ Matrix(a.channels[0].channel.data.affine)
    projection = Matrix.Scale(.2, 4) @ transform.inverted()
    monkeypatch.setattr(in_memory, "_camera_projection", lambda *_: projection)
    prefs.ram_view = "CAMERA"
    b.holder.matrix_world = a.holder.matrix_world @ Matrix.Translation((1000, 0, 0))
    streams._refresh_scene(scene)
    assert a.last_budget == 64 << 20 and b.last_budget == 0
    assert a.channels[0].key and b.channels[0].key == ()
    assert not streams.pool.limits[b.registration]

    b.holder.matrix_world = a.holder.matrix_world
    streams._refresh_scene(scene)
    assert a.last_budget == b.last_budget == 32 << 20
    assert b.channels[0].key == a.channels[0].key


def test_camera_projection_shared_across_channels(reload_scene, monkeypatch):
    from unittest.mock import Mock
    from mathutils import Matrix
    from microscopynodes.blender_state import in_memory

    scene, prefs = reload_scene
    scene.MiN_channelList[1].volume = True
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    stream, = _streams
    assert len(stream.channels) == 2
    projection = Mock(return_value=Matrix.Identity(4))
    monkeypatch.setattr(in_memory, "_camera_projection", projection)
    prefs.ram_view = "CAMERA"
    stream.refresh(interactive=False)
    projection.assert_called_once()


def test_legacy_holder_reload_preserves_timing_and_links(reload_scene):
    from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot
    from microscopynodes.handle_blender_structs.keyframe_handling import (
        REQUESTED_FRAME, REQUESTED_PATH, holder_frame_socket,
    )

    scene, _ = reload_scene
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    holder = scene.MiN_reload
    curve = animdata_get_channelbag_for_assigned_slot(holder.animation_data).fcurves.find(REQUESTED_PATH)
    curve.data_path = holder_frame_socket(holder)[1].path_from_id("value")
    curve.keyframe_points[-1].co.x = 12
    curve.update()
    del holder[REQUESTED_FRAME], holder["_MiN_frame_range"]

    nodes = nodes_for(holder)
    current = nodes[0].node_tree
    legacy = current.copy()
    legacy.interface.remove(legacy.interface.items_tree["Vertex Offset"])
    from microscopynodes.handle_blender_structs.node_handling import new_socket, group_input_output_for_socket
    for node, obj in zip(nodes, (Dataset.from_holder(holder).volume, Dataset.from_holder(holder).surface)):
        tree = node.id_data
        switch = new_socket(tree, _streams[0].channels[0].channel, "NodeSocketBool", "SWITCH")
        getattr(obj.gn_mod.properties.inputs, switch.identifier).value = True
        tree.links.new(group_input_output_for_socket(tree.nodes["Group Input"], switch), node.inputs["Include"])
        node.node_tree = legacy
    scene.MiN_update_settings = False
    assert bpy.ops.microscopynodes.load_background() == {"FINISHED"}
    assert curve.data_path == REQUESTED_PATH
    assert curve.keyframe_points[-1].co.x == 12
    scene.frame_set(4)
    assert holder[REQUESTED_FRAME] == _streams[0].channels[0].key[0] == 1
    for node in nodes:
        assert node.node_tree == current
        assert node.inputs["Channel Affine Matrix"].is_linked
        assert node.inputs["Include"].is_linked
        assert node.outputs["Grid"].is_linked

def test_ram_error_survives_idle_refresh(reload_scene, monkeypatch):
    from microscopynodes.blender_state.streams import _refresh_scene

    scene, _ = reload_scene
    scene.frame_set(0)
    assert bpy.ops.microscopynodes.load() == {"FINISHED"}
    stream, = _streams

    def fail(**kwargs):
        raise RuntimeError("stream update failed")

    with monkeypatch.context() as patch:
        patch.setattr(stream, "refresh", fail)
        _refresh_scene(scene)
    _refresh_scene(scene)
    assert "stream update failed" in scene.MiN_progress_str
    assert "t=0" in scene.MiN_ram_status
    scene.frame_set(1)
    assert "stream update failed" not in scene.MiN_progress_str
    assert "t=1" in scene.MiN_ram_status
    assert not scene.MiN_progress_str
    scene.MiN_progress_str = "Import log"
    scene.frame_set(2)
    assert "t=2" in scene.MiN_ram_status
    assert scene.MiN_progress_str == "Import log"
