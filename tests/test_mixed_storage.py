"""One holder can contain file-backed and streaming imports at the same time."""
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.blender_state import import_pipeline, node_updates
from microscopynodes.streaming import handlers
from microscopynodes.ui.node_menus.volume import MIN_OT_Apply_Import, draw_import
from .test_dataset_state import sources
from .test_file_api import source


def test_one_edit_combines_locations_and_levels(source, tmp_path):
    ds = micn.Dataset(cache_option="PATH", cache_path=tmp_path)
    with ds.multichannel("Mix") as obj:
        a = obj.import_grid(source, resolution=1, name="A")
        b = obj.import_grid(source, cache_option="IN_RAM", name="B")
        c = obj.import_grid(source, resolution=0, cache_option="TEMPORARY", name="C")
        d = obj.import_grid(source, resolution=0, cache_option="PATH", cache_path=tmp_path, name="D")
        first = obj.add_channel("Signal", grid=b.o.grid)
        second = obj.add_channel("Copy", grid=b.o.grid)
    assert list(obj.sources) == ["A", "B", "C", "D"]
    assert [s.cache_option for s in obj.sources.values()] == ["PATH", "IN_RAM", "TEMPORARY", "PATH"]
    assert [s.resolution for s in obj.sources.values()] == [1, "dynamic", 0, 0]
    assert len({s.node["_MiN_source_id"] for s in obj.sources.values()}) == 4
    assert a.cache_path == d.cache_path == str(tmp_path)
    assert b.cache_path is None and c.cache_path is None
    assert len(list(tmp_path.rglob("*.vdb"))) == 2
    holder = ds.holder.object
    assert holder["_MiN_cache_option"] == "PATH"
    reader = handlers.stream_for_holder(holder)
    assert [ch.nodes for ch in reader.channels] == [[b.node]]
    assert b.update_storage(cache_option="PATH", cache_path=tmp_path) is b
    assert handlers.stream_for_holder(holder) is None
    assert not holder.get("_MiN_packed_volume_data") and len(holder.data.vertices) == 1
    assert b.resolution == 0 and b.cache_option == "PATH"
    assert first.import_node.node == second.import_node.node == b.node
    restored = micn.Dataset.from_holder(holder).objects["Mix"].sources["A"]
    restored.update_storage(cache_option="IN_RAM", resolution=None)
    assert restored.resolution == "dynamic" and b.cache_option == "PATH"
    assert handlers.stream_for_holder(holder).channels[0].nodes == [a.node]


def test_hidden_import_keeps_stream_until_deletion(sources):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        a = obj.import_grid(sources[0], name="A")
        b = obj.import_grid(sources[1], name="B")
        b.i.include.socket.default_value = False
    reader = handlers.stream_for_holder(ds.holder.object)
    a.update_storage(cache_option="TEMPORARY")
    assert handlers.stream_for_holder(ds.holder.object) is reader
    assert len(reader.channels) == 1 and not reader.channels[0].enabled
    assert len(ds.holder.object.data.vertices) == 1
    b.i.include.socket.default_value = True
    bpy.context.scene.frame_set(1)
    assert reader.channels[0].nodes == [b.node] and reader.channels[0].key[0] == 1
    with obj.edit():
        obj.node_tree.nodes.remove(b.node)
    assert handlers.stream_for_holder(ds.holder.object) is None
    assert not ds.holder.object.get("_MiN_packed_volume_data")


def test_project_storage_and_validation(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        with pytest.raises(ValueError, match="Save the project"):
            obj.import_grid(sources[0], cache_option="WITH_PROJECT")
        with pytest.raises(ValueError, match="dynamic|Dynamic"):
            obj.import_grid(sources[0], cache_option="TEMPORARY", resolution="dynamic")
        assert not obj.sources
        raw = obj.import_grid(sources[0])
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "cells.blend"), relative_remap=False)
    raw.update_storage(cache_option="WITH_PROJECT")
    assert raw.cache_option == "WITH_PROJECT"
    inputs = raw.node.inputs
    values = {key: inputs[key].default_value
              for key in ("cache_dir", "dataset_hash", "scale", "masked", "channel_ix")}
    path = Path(bpy.path.abspath(inputs["template_str"].default_value.format(t=0, **values)))
    assert path.is_file() and path.is_relative_to(tmp_path)


def test_failed_mixed_stage_keeps_existing_grid(sources, tmp_path, monkeypatch):
    ds = micn.Dataset(sources[0])
    holder = ds.holder.object
    before = ds.holder.dataset_intermediate_bbox.copy()
    reader = handlers.stream_for_holder(holder)
    def fail(*args):
        raise RuntimeError("local read failed")
    monkeypatch.setattr(handlers.pool, "local_result", fail)
    with pytest.raises(RuntimeError, match="local read failed"):
        with ds.multichannel("Mix") as obj:
            disk = obj.import_grid(sources[1], cache_option="PATH", cache_path=tmp_path)
            ram = obj.import_grid(np.ones((4, 4, 4)), cache_option="IN_RAM")
    assert disk.node.get("_MiN_unloaded") and ram.node.get("_MiN_unloaded")
    assert handlers.stream_for_holder(holder) is reader
    np.testing.assert_array_equal(ds.holder.dataset_intermediate_bbox, before)


def test_cancel_node_export(sources, tmp_path, monkeypatch):
    ds = micn.Dataset(sources[0])
    node = next(iter(ds.volume.sources.values())).node
    node.cache_option = "PATH"
    node.cache_path = str(tmp_path)
    node.resolution = "0"
    closed = []
    worker = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(import_pipeline, "LocalFileProcess", lambda *a, **k: worker)
    context = bpy.context
    wm = context.window_manager
    job = import_pipeline.prepare_data(node_updates.settings_request(node), modal=True)
    ops = []
    layout = SimpleNamespace(context_pointer_set=lambda *args: None, row=lambda **kw: layout,
                             label=lambda **kw: None, prop=lambda *args, **kw: None,
                             operator=lambda name, **kw: ops.append(name))
    monkeypatch.setattr(MIN_OT_Apply_Import, "running_node", node.as_pointer())
    wm.MiN_load_running = True
    try:
        draw_import(node, context, layout)
        assert "microscopynodes.cancel_load" in ops
        assert bpy.ops.microscopynodes.cancel_load() == {"FINISHED"}
        operator = SimpleNamespace(job=job, _cleanup=lambda context: job.close())
        assert MIN_OT_Apply_Import.modal(operator, context, SimpleNamespace(type="TIMER")) == {"CANCELLED"}
        assert closed and node.applied_settings.cache_option == "IN_RAM"
    finally:
        wm.MiN_load_running = wm.MiN_cancel_load_requested = False
        job.close()


def test_late_export_preserves_newer_binding(sources, tmp_path):
    ds = micn.Dataset(sources[0], cache_option="TEMPORARY")
    raw = next(iter(ds.volume.sources.values()))
    node = raw.node
    node.cache_option = "PATH"
    node.cache_path = str(tmp_path)
    job = import_pipeline.prepare_data(node_updates.settings_request(node))
    try:
        newer = tmp_path / "newer"
        newer.mkdir()
        raw.update_storage(cache_option="PATH", cache_path=newer)
        with pytest.raises(ValueError, match="changed during preparation"):
            import_pipeline.apply_import(job)
        assert raw.cache_path == str(newer)
    finally:
        job.close()


def test_replaced_file_gets_new_cache(sources, tmp_path):
    import os
    ds = micn.Dataset(sources[0], cache_option="PATH", cache_path=tmp_path)
    raw = next(iter(ds.volume.sources.values()))
    original = set(tmp_path.rglob("*.vdb"))
    assert len(original) == 2
    job = import_pipeline.prepare_data(node_updates.settings_request(raw.node))
    try:
        stamp = sources[0].stat().st_mtime_ns + 2_000_000_000
        os.utime(sources[0], ns=(stamp, stamp))
        with pytest.raises(ValueError, match="changed during preparation"):
            import_pipeline.apply_import(job)
    finally:
        job.close()
    raw.update_storage()
    current = set(tmp_path.rglob("*.vdb"))
    assert original < current and len(current) == 4


def test_recipe_sibling_keeps_shared_ram_grid(sources):
    from .test_node_updates import shared

    ds = shared(sources, "IN_RAM")
    raw = ds.volume.channels["DNA"].import_node
    sibling = ds.surface.channels["DNA"].import_node
    reader = handlers.stream_for_holder(ds.holder.object)
    raw.update_storage(cache_option="TEMPORARY")
    assert raw.cache_option == "TEMPORARY" and sibling.cache_option == "IN_RAM"
    assert raw.node["_MiN_binding_id"] != sibling.node["_MiN_binding_id"]
    assert raw.i.include.socket.is_linked and sibling.i.include.socket.is_linked
    assert handlers.stream_for_holder(ds.holder.object) is reader
    assert reader.channels[0].nodes == [sibling.node]


def test_panel_reads_applied_recipe_settings(source, tmp_path):
    from microscopynodes.ui.gui_to_data_model import reload_selection

    ds = micn.Dataset(source)
    holder = ds.holder.object
    assert "_MiN_source" not in holder and "_MiN_scale" not in holder
    volume, = ds.volume.sources.values()
    volume.update_storage(cache_option="PATH", cache_path=tmp_path, resolution=1)
    # Pending controls and obsolete fields in an old .blend are not applied data.
    volume.node["resolution"] = 0
    holder["_MiN_source"] = "stale.tif"
    holder["_MiN_scale"] = "DYNAMIC"
    assert holder["_MiN_cache_option"] == "IN_RAM"
    assert reload_selection(holder) == (str(source), ("PATH", str(tmp_path), 1))
    scene = bpy.context.scene
    scene.MiN_reload = holder
    assert scene.MiN_input_file == str(source)
    assert scene.MiN_cache_option == "PATH" and scene.MiN_cache_path == str(tmp_path)
    assert scene.MiN_selected_array_option == "1"
    with ds.multichannel("Independent") as obj:
        extra = obj.import_grid(np.ones((4, 4, 4)))
    assert extra.is_ram and extra.resolution == "dynamic"
    assert reload_selection(holder) == (str(source), ("PATH", str(tmp_path), 1))


@pytest.mark.parametrize("mixed", ["scale", "storage"])
def test_mixed_panel_settings_preserve_bindings(source, tmp_path, mixed):
    from microscopynodes.ui.ops import gui_request
    from microscopynodes.ui.gui_to_data_model import reload_selection

    ds = micn.Dataset(source, surface=True, resolution=0)
    surface, = ds.surface.sources.values()
    if mixed == "scale":
        surface.update_storage(resolution=1)
    else:
        surface.update_storage(cache_option="PATH", cache_path=tmp_path, resolution=0)
    holder = ds.holder.object
    assert reload_selection(holder) == (str(source), None)
    scene = bpy.context.scene
    scene.MiN_reload = holder
    scene.MiN_update_data = scene.MiN_update_settings = True
    with pytest.raises(ValueError, match="different scales or storage"):
        gui_request(bpy.context)
    before = [(n["_MiN_binding_id"], n.inputs["scale"].default_value) for n in ds._imports()]
    scene.MiN_update_data = False
    try:
        import_pipeline.run_import(gui_request(bpy.context))
    finally:
        scene.MiN_update_data = True
    assert before == [(n["_MiN_binding_id"], n.inputs["scale"].default_value) for n in ds._imports()]
    assert reload_selection(holder) == (str(source), None)


def test_open_and_inspect_without_reader_io(sources, tmp_path, monkeypatch):
    from microscopynodes.ui.gui_to_data_model import reload_selection

    ds = micn.Dataset(sources[0])
    holder = ds.holder.object.name
    bpy.context.scene.MiN_reload = ds.holder.object
    path = str(tmp_path / "suspended.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    sources[0].rename(tmp_path / "missing.tif")
    calls = []

    def unexpected(*args, **kwargs):
        calls.append(args)
        raise AssertionError("Opening or inspecting the scene must not open the data")

    monkeypatch.setattr("microscopynodes.ui.file_selection.get_loader", unexpected)
    monkeypatch.setattr("microscopynodes.io.readers.open_source_array", unexpected)
    monkeypatch.setattr("microscopynodes.streaming.dataset.read_source_options", unexpected)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    restored = micn.Dataset.from_holder(bpy.data.objects[holder])
    assert handlers.stream_for_holder(restored.holder.object) is None
    assert reload_selection(restored.holder.object) == (str(sources[0]), ("IN_RAM", None, "dynamic"))
    assert not calls
