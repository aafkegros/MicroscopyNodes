"""Pending edits are stored on Blender nodes and only applied to the selected binding."""
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
import pytest
import tifffile

import microscopynodes as micn
from microscopynodes.blender_state import import_pipeline, node_updates
from microscopynodes.streaming import handlers
from microscopynodes.nodes.geometry.import_node import _channels, _scales
from .test_dataset_state import sources
from .test_file_api import source


def apply(node, **kwargs):
    with bpy.context.temp_override(microscopy_import=node):
        assert bpy.ops.microscopynodes.apply_import(**kwargs) == {"FINISHED"}


def test_scale_and_location(source, tmp_path):
    ds = micn.Dataset(source)
    entry, = ds.volume.channels.values()
    raw = entry.import_node
    n = raw.node
    assert n.resolution == "DYNAMIC" and n.applied_settings == n.requested_settings
    assert [item[0] for item in _scales(n, None)] == ["DYNAMIC", "0", "1"]
    affine = raw.affine
    affine[0, 3] += 10
    raw.update_affine(affine)
    entry.shader.opacity = .37
    include = n.inputs["Include"].links[0].from_socket
    n.resolution = "1"
    stream = handlers.stream_for_holder(ds.holder.object)
    stream.prepare_view()
    assert stream.channels[0].mode == "Multiscale"
    assert n.inputs["scale"].default_value == 0
    apply(n)
    assert n.inputs["scale"].default_value == 1
    assert n.inputs["Scale Mode"].default_value == "Static Scale"
    np.testing.assert_allclose(raw.affine, affine @ np.diag([2., 2., 2., 1.]), atol=1e-5)
    n.cache_option = "PATH"
    n.cache_path = str(tmp_path)
    apply(n)
    assert n.applied_settings == n.requested_settings
    assert n.inputs["Source"].default_value == "VDB"
    assert handlers.stream_for_holder(ds.holder.object) is None
    original = n.inputs["dataset_hash"].default_value
    apply(n, reload=True)
    assert n.inputs["dataset_hash"].default_value != original
    n.cache_option = "IN_RAM"
    n.resolution = "DYNAMIC"
    apply(n)
    assert n.applied_settings == n.requested_settings
    assert n.inputs["Source"].default_value == "In RAM"
    np.testing.assert_allclose(raw.affine, affine, atol=1e-5)
    assert n.inputs["Include"].links[0].from_socket == include
    assert entry.import_node.node == n and entry.shader.opacity == pytest.approx(.37)


def test_independent_menus_and_saved_edits(sources, tmp_path, monkeypatch):
    path = tmp_path / "two.tif"
    tifffile.imwrite(path, np.ones((2, 8, 8), dtype="u2"), metadata={"axes": "CYX"}, photometric="minisblack")
    ds = micn.Dataset(cache_option="PATH", cache_path=tmp_path)
    with ds.multichannel("Mix") as obj:
        a = obj.import_grid(sources[0], name="A").node
        b = obj.import_grid(sources[1], name="B").node
    assert a.node_tree == b.node_tree
    a.file_path = str(path)
    with pytest.raises(ValueError, match="Refresh"):
        node_updates.settings_request(a)
    with bpy.context.temp_override(microscopy_import=a):
        assert bpy.ops.microscopynodes.refresh_import() == {"FINISHED"}
    assert len(_channels(a, None)) == 2 and len(_channels(b, None)) == 1
    a.channel = "1"
    assert obj.sources["A"].path == str(sources[0])
    name = ds.holder.object.name
    blend = str(tmp_path / "pending.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True, relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)
    obj = micn.Dataset.from_holder(bpy.data.objects[name]).objects["Mix"]
    raw = obj.sources["A"]
    n = raw.node
    with monkeypatch.context() as patch:
        patch.setattr(node_updates, "_read_options", lambda *args: pytest.fail("Menu reopened the file"))
        assert n.file_path == str(path) and n.channel == "1"
        assert len(_channels(n, None)) == 2
        assert raw.path == str(sources[0]) and raw.channel_index == 0
    apply(n)
    assert raw.path == str(path) and raw.channel_index == 1
    assert obj.sources["B"].path == str(sources[1])


def test_cancel_and_invalid_edits(sources, tmp_path, monkeypatch):
    ds = micn.Dataset(sources[0])
    entry, = ds.volume.channels.values()
    n = entry.import_node.node
    original = n.applied_settings
    previous = handlers.stream_for_holder(ds.holder.object)
    n.cache_option = "PATH"
    with pytest.raises(ValueError, match="fixed level"):
        node_updates.settings_request(n)
    n.resolution = "0"
    n.cache_path = str(tmp_path / "missing")
    with pytest.raises(ValueError, match="existing cache"):
        node_updates.settings_request(n)
    n.cache_path = str(tmp_path)
    closed = []
    worker = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(import_pipeline, "LocalFileProcess", lambda *a, **k: worker)
    job = import_pipeline.prepare_data(node_updates.settings_request(n, reload=True), modal=True)
    assert not job.ready
    staging = Path(job.model.channels[0].cache_path)
    assert staging.is_dir()
    job.close()
    assert not staging.exists()
    assert closed and n.applied_settings == original
    n.file_path = str(tmp_path / "missing.invalid")
    with pytest.raises(ValueError):
        node_updates.refresh_choices(n)
    assert n.applied_settings == original and entry.import_node.node == n
    assert handlers.stream_for_holder(ds.holder.object) is previous


def test_storage_change_preserves_sibling(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        a = obj.import_grid(sources[0], name="A").node
        b = obj.import_grid(sources[1], name="B").node
    a.cache_option = "TEMPORARY"
    a.resolution = "0"
    stream = handlers.stream_for_holder(ds.holder.object)
    apply(a)
    assert a.applied_settings.cache_option == "TEMPORARY"
    assert handlers.stream_for_holder(ds.holder.object) is stream
    assert {node for c in stream.channels for node in c.nodes} == {b}
    bpy.context.scene.frame_set(1)
    assert stream.channels[0].key[0] == 1
    a.cache_option = "IN_RAM"
    apply(a)
    stream = handlers.stream_for_holder(ds.holder.object)
    assert {node for c in stream.channels for node in c.nodes} == {a, b}


def test_ram_edits_coalesce_and_files_wait_for_apply(sources, monkeypatch):
    from microscopynodes.ui.node_menus import volume

    now = 0.
    monkeypatch.setattr(volume, "monotonic", lambda: now)
    ds = micn.Dataset(sources[0])
    node = next(iter(ds.volume.sources.values())).node
    assert volume._flush_edits() is None
    node.file_path = "invalid.tif"
    node.file_path = str(sources[1])
    assert volume._flush_edits() == pytest.approx(.3)
    assert node.applied_settings.path == str(sources[0])
    now = 1.
    assert volume._flush_edits() is None
    assert node.requested_settings == node.applied_settings
    assert node.file_path == str(sources[1])
    node.resolution = "0"
    now = 2.
    assert volume._flush_edits() is None
    assert node.inputs["Scale Mode"].default_value == "Static Scale"
    node.resolution = "DYNAMIC"
    node.cache_option = "TEMPORARY"
    node.resolution = "0"
    now = 3.
    assert volume._flush_edits() is None
    assert node.applied_settings.cache_option == "IN_RAM"
    apply(node)
    assert node.applied_settings.cache_option == "TEMPORARY"
    node.cache_option = "IN_RAM"
    node.id_data.nodes.remove(node)
    now = 4.
    assert volume._flush_edits() is None


def test_live_wrapper_settings_and_apply(sources, tmp_path, monkeypatch):
    ds = micn.Dataset()
    with ds.multichannel("Mix") as obj:
        raw = obj.import_grid(sources[0], name="DNA")
        assert not raw.is_bound and not raw.is_ram

    n = raw.node
    assert raw.is_bound and raw.is_ram
    original = raw.applied_settings
    assert original.path == str(sources[0]) and original.channel == 0
    assert original.cache_option == "IN_RAM" and original.cache_path is None
    assert original.resolution == "dynamic"
    with pytest.raises(AttributeError):
        original.channel = 3

    with monkeypatch.context() as patch:
        patch.setattr(node_updates, "_read_options", lambda *args: pytest.fail("Unexpected metadata read"))
        assert raw.apply_settings() is raw
        n.inputs["Scale Mode"].default_value = "Static Scale"
        assert raw.applied_settings.resolution == raw.resolution == 0
        assert original.resolution == raw.requested_settings.resolution == "dynamic"
        n.inputs["Scale Mode"].default_value = "Multiscale"
        n.inputs["Include"].default_value = False
        assert n in ds._ram_imports() and raw.is_ram
        n.inputs["Include"].default_value = True
        n.cache_option = "PATH"
        n.cache_path = str(tmp_path)
        assert raw.requested_settings.cache_path == str(tmp_path)
        with pytest.raises(ValueError, match="fixed level"):
            raw.apply_settings()
        assert raw.applied_settings == original

    n.resolution = "0"
    assert raw.apply_settings() is raw
    assert raw.is_bound and not raw.is_ram and not list(ds._ram_imports())
    assert raw.applied_settings == raw.requested_settings
    assert raw.cache_option == "PATH" and raw.cache_path == str(tmp_path)
    assert original.cache_option == "IN_RAM"
