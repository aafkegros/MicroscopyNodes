"""Saved RAM grids stay usable offline until explicitly restarted."""
import subprocess
import sys
import textwrap

import bpy
import numpy as np

import microscopynodes as micn
from microscopynodes.streaming import handlers
from .test_dataset_state import sources


def fresh(script):
    result = subprocess.run([sys.executable, "-c", textwrap.dedent(script)],
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr


def test_holder_packs_aligned_ranges():
    from microscopynodes.blender_objects.holder import Holder

    holder = Holder().object
    mesh = holder.data
    try:
        ranges = [np.arange(1, 5, dtype="f4"), np.arange(5, 7, dtype="f4")]
        assert Holder.pack_volume_data(holder, ranges) == [0, 2]
        packed = np.empty(9, dtype="f4")
        mesh.vertices.foreach_get("co", packed)
        np.testing.assert_array_equal(packed, [1, 2, 3, 4, 0, 0, 5, 6, 0])
        assert Holder.pack_volume_data(holder, ranges[1:]) == [0]
        assert len(mesh.vertices) == 1
        np.testing.assert_array_equal(mesh.vertices[0].co, [5, 6, 0])
    finally:
        bpy.data.objects.remove(holder, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def test_append_retains_offline_ranges_until_removed(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        missing = obj.import_grid(sources[0])
        array = obj.import_grid(np.arange(512, dtype="f4").reshape(8, 8, 8))
    holder = ds.holder.object
    handlers.stop_streams()
    sources[0].rename(tmp_path / "offline.tif")
    with obj.edit():
        live = obj.import_grid(sources[1])
    reader = handlers.stream_for_holder(holder)
    assert len(reader.unavailable) == 2
    vertices = (512 + 2) // 3
    assert len(holder.data.vertices) == 3 * vertices
    with obj.edit():
        obj.node_tree.nodes.remove(missing.node)
    assert len(reader.unavailable) == 1
    assert len(holder.data.vertices) == 2 * vertices
    with obj.edit():
        obj.node_tree.nodes.remove(live.node)
    assert handlers.stream_for_holder(holder) is None
    assert len(holder.data.vertices) == vertices
    assert array.node.inputs["Vertex Offset"].default_value == 0
    assert all(callback not in callbacks for callbacks, callback in handlers._handlers())
    with obj.edit():
        obj.node_tree.nodes.remove(array.node)
    assert not holder.get("_MiN_packed_volume_data")
    assert len(holder.data.vertices) == 1


def test_scene_refresh_pauses_other_reader(sources):
    ds = micn.Dataset(sources[0])
    holder = ds.holder.object
    reader = handlers.stream_for_holder(holder)
    other = bpy.data.scenes.new("Other")
    try:
        handlers._refresh_scene(other)
        assert handlers.stream_for_holder(holder) is reader
        assert reader not in handlers.pool.tickets
        assert other.MiN_ram_status == ""
        bpy.context.scene.frame_set(1)
        assert reader.channels[0].key[0] == 1
    finally:
        bpy.data.scenes.remove(other)


def test_packed_geometry_survives_without_reader(sources, tmp_path):
    model = micn.DatasetModel.from_file(sources[0])
    model.channels[0].viz.surface = True
    ds = micn.Dataset(model)
    holder = ds.holder.object
    packed = np.empty(len(holder.data.vertices)*3, dtype="f4")
    holder.data.vertices.foreach_get("co", packed)
    assert packed.any()
    np.save(tmp_path / "packed.npy", packed)
    count = len(ds.surface.object.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)
    assert count > 0
    blend = str(tmp_path / "cells.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, relative_remap=False)
    handlers.stop_streams()
    sources[0].rename(tmp_path / "offline.tif")
    fresh(f"""
        import bpy, numpy as np
        import microscopynodes as micn
        from microscopynodes.streaming import handlers
        micn._test_register()
        bpy.ops.wm.open_mainfile(filepath={blend!r})
        holder = bpy.data.objects[{holder.name!r}]
        ds = micn.Dataset.from_holder(holder)
        saved = np.load({str(tmp_path / "packed.npy")!r})
        packed = np.empty(len(holder.data.vertices)*3, dtype="f4")
        holder.data.vertices.foreach_get("co", packed)
        np.testing.assert_array_equal(packed, saved)
        surface = ds.surface.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
        assert len(surface.data.vertices) == {count}
        assert handlers.stream_for_holder(holder) is None and handlers.pool.reader.process is None
        micn.unregister()
    """)


def test_restart_mixed_in_fresh_process(sources, tmp_path):
    ds = micn.Dataset(cache_option="PATH", cache_path=tmp_path)
    with ds.multichannel("Mix") as obj:
        disk = obj.import_grid(sources[0], name="Disk")
        live = obj.import_grid(sources[1], name="Live", cache_option="IN_RAM")
        entry = obj.add_channel("Signal", grid=live.o.grid)
        include = entry.expose_input("Include", live.i.include)
        include.keyframe_insert(frame=0)
        obj.add_channel("Disk", grid=disk.o.grid)
    live.update_affine(np.diag([2., 1., 1., 1.]))
    live.node.cache_option = "TEMPORARY"
    live.node.resolution = "0"
    holder = ds.holder.object.name
    blend = str(tmp_path / "mix.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, relative_remap=False)
    handlers.stop_streams()
    sources[0].unlink()
    fresh(f"""
        import bpy, numpy as np
        import microscopynodes as micn
        from microscopynodes.streaming import handlers
        micn._test_register()
        bpy.ops.wm.open_mainfile(filepath={blend!r})
        ds = micn.Dataset.from_holder(bpy.data.objects[{holder!r}])
        obj = ds.objects["Mix"]
        live = obj.sources["Live"]
        disk = obj.sources["Disk"]
        assert not handlers._streams
        assert live.is_bound and live.is_ram
        assert live.requested_settings.cache_option == "TEMPORARY"
        assert live.applied_settings.cache_option == "IN_RAM"
        assert bpy.ops.microscopynodes.restart_reader.poll()
        state = disk.node.inputs["dataset_hash"].default_value
        links = len(obj.node_tree.links)
        assert bpy.ops.microscopynodes.restart_reader() == {{"FINISHED"}}
        reader = handlers.stream_for_holder(ds.holder.object)
        assert reader, bpy.context.scene.MiN_progress_str
        bpy.context.scene.frame_set(1)
        assert reader.channels[0].key[0] == 1
        assert live.resolution == "dynamic" and live.node.cache_option == "TEMPORARY"
        assert live.cache_option == "IN_RAM" and disk.cache_option == "PATH"
        assert disk.node.inputs["dataset_hash"].default_value == state
        np.testing.assert_allclose(live.affine, np.diag([2., 1., 1., 1.]))
        assert len(obj.node_tree.links) == links and live.i.include.socket.is_linked
        assert obj.object.animation_data.action
        handlers.stop_streams()
        micn.unregister()
    """)


def test_partial_recovery_and_retry(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        obj.import_grid(sources[0], name="Missing")
        obj.import_grid(np.arange(512, dtype="f4").reshape(8, 8, 8), name="Array")
        obj.import_grid(sources[1], name="Live")
    holder = ds.holder.object.name
    path = str(tmp_path / "offline.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    ds = micn.Dataset.from_holder(bpy.data.objects[holder])
    obj = ds.objects["Mix"]

    def values(label):
        data = np.empty(len(ds.holder.object.data.vertices)*3, dtype="f4")
        ds.holder.object.data.vertices.foreach_get("co", data)
        start = obj.sources[label].node.inputs["Vertex Offset"].default_value * 3
        return data[start:start+512]

    missing = values("Missing")
    array = values("Array")
    offline = sources[0].rename(tmp_path / "offline.tif")
    assert bpy.ops.microscopynodes.restart_reader() == {"FINISHED"}
    bpy.context.scene.frame_set(1)
    reader = handlers.stream_for_holder(ds.holder.object)
    assert reader and len(reader.channels) == 1 and reader.channels[0].key[0] == 1
    assert "Missing" in bpy.context.scene.MiN_progress_str and "Array" in bpy.context.scene.MiN_progress_str
    np.testing.assert_array_equal(values("Missing"), missing)
    np.testing.assert_array_equal(values("Array"), array)
    offline.rename(sources[0])
    assert bpy.ops.microscopynodes.restart_reader() == {"FINISHED"}
    reader = handlers.stream_for_holder(ds.holder.object)
    assert len(reader.channels) == 2 and len(reader.unavailable) == 1
    assert not obj.sources["Missing"].node.import_error
    assert "offline" in obj.sources["Array"].node.import_error
    np.testing.assert_array_equal(values("Array"), array)


def test_open_without_extension(sources, tmp_path):
    ds = micn.Dataset(sources[0], surface=True)
    holder = ds.holder.object
    surface = ds.surface.object
    count = len(surface.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)
    assert count > 0
    blend = str(tmp_path / "without-extension.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, relative_remap=False)
    fresh(f"""
        import bpy
        bpy.ops.wm.open_mainfile(filepath={blend!r})
        assert not hasattr(bpy.types, "MicroscopyVolumeNode")
        assert len(bpy.data.objects[{holder.name!r}].data.vertices) == {len(holder.data.vertices)}
        obj = bpy.data.objects[{surface.name!r}]
        assert len(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices) == {count}
    """)


def test_add_menu_uses_owning_tree(sources, tmp_path):
    from microscopynodes.ui.node_menus.geometry_ops import _initialize_import

    ds = micn.Dataset(cache_option="PATH", cache_path=tmp_path)
    with ds.multichannel("Mix") as obj:
        tree = obj.node_tree
    other = micn.Dataset(sources[0])
    bpy.context.scene.MiN_reload = other.holder.object
    node = tree.nodes.new("MicroscopyVolumeNode")
    _initialize_import(node)
    assert node.inputs["Holder"].default_value == ds.holder.object
    assert node.cache_option == "PATH" and node.cache_path == str(tmp_path)
    assert node.get("_MiN_unloaded") and node.resolution == "0"
    duplicate = obj.object.copy()
    bpy.context.collection.objects.link(duplicate)
    ambiguous = tree.nodes.new("MicroscopyVolumeNode")
    _initialize_import(ambiguous)
    assert not ambiguous.inputs["Holder"].default_value and "single-user" in ambiguous.import_error
    isolated = bpy.data.node_groups.new("Isolated", "GeometryNodeTree").nodes.new("MicroscopyVolumeNode")
    _initialize_import(isolated)
    assert not isolated.inputs["Holder"].default_value and "dataset object" in isolated.import_error


def test_legacy_storage_from_sockets(sources, tmp_path):
    import pytest
    ds = micn.Dataset(sources[0], cache_option="PATH", cache_path=tmp_path)
    tree = ds.volume.node_tree
    current = next(iter(ds.volume.sources.values())).node
    node = tree.nodes.new("GeometryNodeGroup")
    node.node_tree = current.node_tree
    node["_MiN_source_id"] = "ch_id5"
    node.label = "Legacy"
    for name in ("Holder", "Source", "original_path", "cache_dir", "dataset_hash"):
        node.inputs[name].default_value = current.inputs[name].default_value
    legacy = ds.volume.sources["Legacy"]
    assert legacy.cache_option == "PATH" and legacy.cache_path == str(tmp_path)
    assert legacy.is_bound and not legacy.is_ram
    assert legacy.requested_settings == legacy.applied_settings
    assert legacy.apply_settings() is legacy
    node.inputs["cache_dir"].default_value = ""
    assert legacy.cache_option is None
    with pytest.raises(ValueError, match="cache_option"):
        legacy.update_source(micn.SourceModel.from_file(sources[1]))
    assert legacy.path == str(sources[0])
    legacy.update_storage(cache_option="TEMPORARY")
    assert legacy.cache_option == "TEMPORARY" and legacy.node.bl_idname == "GeometryNodeGroup"


def test_file_edit_does_not_resume_saved_ram(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        obj.import_grid(sources[0], name="Live")
        obj.import_grid(sources[1], name="Disk", cache_option="TEMPORARY")
    holder = ds.holder.object.name
    path = str(tmp_path / "suspended.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    ds = micn.Dataset.from_holder(bpy.data.objects[holder])
    sources[0].unlink()
    count = len(ds.holder.object.data.vertices)
    ds.objects["Mix"].sources["Disk"].update_storage(cache_option="PATH", cache_path=tmp_path)
    assert len(ds.holder.object.data.vertices) == count > 1
    assert not handlers._streams and bpy.ops.microscopynodes.restart_reader.poll()
    assert bpy.ops.microscopynodes.restart_reader() == {"FINISHED"}
    assert not handlers._streams and "Live" in bpy.context.scene.MiN_progress_str
    assert len(ds.holder.object.data.vertices) == count
