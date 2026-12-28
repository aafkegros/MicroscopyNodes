"""Single-node source changes and independent calibration."""
import bpy
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.streaming import handlers
from microscopynodes.nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume
from .test_dataset_state import sources


def matrix(node):
    values = [[node.inputs[f"Affine {r}{c}"].default_value for c in "XYZT"] for r in "XYZ"]
    return np.array([*values, [0, 0, 0, 1]])


def shared(sources, storage):
    model = micn.DatasetModel.from_file(sources[0], cache_option=storage, cache_path=sources[0].parent)
    model.channels[0].viz.surface = True
    model.channels[0].viz.name = "DNA"
    return micn.Dataset(model)


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_independent_replacement(sources, storage):
    ds = shared(sources, storage)
    holder = ds.holder.object
    vol = ds.volume.channels["DNA"]
    sibling = ds.surface.channels["DNA"]
    original = sibling.import_node
    count = len(ds.volume.node_tree.nodes)
    assert isinstance(vol.import_node, ImportMicroscopyVolume)
    assert isinstance(sibling.import_node, ImportMicroscopyVolume)
    imported = vol.import_node
    target = imported.node
    assert vol.import_node.o.grid.socket == target.outputs['Grid']
    assert vol.import_node.i.include.socket == target.inputs['Include']
    assert len(ds.volume.node_tree.nodes) == count
    target.inputs["Normalized"].default_value = False
    vol.shader.opacity = .27
    link = vol.grid.socket
    affine = np.eye(4)
    affine[0, 3] = 4
    unchanged = matrix(target)
    sibling.import_node.update_affine(affine)
    np.testing.assert_allclose(matrix(target), unchanged)
    assert matrix(sibling.import_node.node)[0, 3] == pytest.approx(4 - ds.holder.dataset_intermediate_bbox[0][0])
    before = matrix(sibling.import_node.node)
    other = micn.SourceModel.from_file(sources[1], name="Signal")
    new = imported.update_source(other)
    assert new.node != original.node
    assert vol.import_node.node == new.node and new.path == str(sources[1])
    assert sibling.import_node.node == original.node and original.path == str(sources[0])
    assert vol.import_node.node == target and vol.grid.socket == link
    assert vol.shader.opacity == pytest.approx(.27)
    assert not target.inputs["Normalized"].default_value
    np.testing.assert_allclose(matrix(sibling.import_node.node), before)
    if storage == "IN_RAM":
        stream = handlers.stream_for_holder(holder)
        assert len(stream.channels) == 2
        assert target.inputs["Vertex Offset"].default_value != sibling.import_node.node.inputs["Vertex Offset"].default_value
    imported.update_affine(np.diag([2., 2., 2., 1.]))
    assert matrix(target)[0, 0] == 2
    np.testing.assert_allclose(matrix(sibling.import_node.node), before)
    for invalid in (original, original.node):
        with pytest.raises(TypeError, match="SourceModel"):
            new.update_source(invalid)
    assert new.path == str(sources[1])
    np.testing.assert_allclose(matrix(sibling.import_node.node), before)


def test_scripted_node(sources):
    ds = micn.Dataset()
    with ds.multichannel("Custom") as vol:
        imported = vol.import_grid(sources[0], name="Initial")
        a = vol.add_channel("A", grid=imported.o.grid)
        b = vol.add_channel("B", grid=imported.o.grid)
    old = a.import_node
    imported.node.inputs["Include"].default_value = False
    updated = imported.update_source(micn.SourceModel.from_array(np.ones((4, 4, 4)), name="Changed"))
    assert not a.included
    assert updated is imported and updated.node == old.node and len(vol.sources) == 1
    assert a.import_node.node == b.import_node.node == updated.node
    assert len(handlers.stream_for_holder(ds.holder.object).channels) == 1
    imported.update_affine(np.diag([3., 1., 1., 1.]))
    assert matrix(imported.node)[0, 0] == 3
    assert list(vol.channels) == ["A", "B"]


def test_affine_culling_and_no_unnecessary_reads(sources, monkeypatch):
    from mathutils import Matrix
    from microscopynodes.streaming import viewport
    from microscopynodes.ui.preferences import addon_preferences

    ds = shared(sources, "IN_RAM")
    holder = ds.holder.object
    stream = handlers.stream_for_holder(holder)
    imported = ds.surface.channels["DNA"].import_node
    target = imported.node
    original = matrix(target)
    original[:3, 3] += ds.holder.dataset_intermediate_bbox[0]
    moved = original.copy()
    moved[0, 3] += 1000
    with monkeypatch.context() as patch:
        patch.setattr(handlers.pool, "read_sync", lambda *_: pytest.fail("Unexpected data read"))
        imported.update_affine(moved)
    assert handlers.stream_for_holder(holder) is stream
    projection = Matrix.Scale(.1, 4) @ holder.matrix_world.inverted()
    monkeypatch.setattr(addon_preferences(), "ram_view", "AUTO")
    monkeypatch.setattr(viewport, "_viewport_projection", lambda *_: projection)
    handlers._refresh_scene(bpy.context.scene)
    assert any(c.visible for c in stream.channels)
    assert not next(c for c in stream.channels if target in c.nodes).visible
    imported.update_affine(original)
    assert len(stream.channels) == 1 and stream.channels[0].key

    # A new staging stream must respect calibration edited on retained sources.
    imported.update_affine(moved)
    with monkeypatch.context() as patch:
        patch.setattr(handlers.pool, "read_sync", lambda *_: pytest.fail("Reread a culled file"))
        with ds.volume() as volume:
            micn.recipes.volume(volume, np.ones((4, 4, 4)), name="Second")
    retained = next(c for c in handlers.stream_for_holder(holder).channels if target in c.nodes)
    assert not retained.visible and not retained.key


def test_reject_invalid_updates_before_writing(sources, monkeypatch):
    from microscopynodes.blender_state import import_pipeline

    ds = shared(sources, "IN_RAM")
    stream = handlers.stream_for_holder(ds.holder.object)
    imported = ds.volume.channels["DNA"].import_node
    target = imported.node
    before = matrix(target)
    with pytest.raises(ValueError, match="invertible"):
        imported.update_affine(np.diag([0, 1, 1, 1]))
    with pytest.raises(ValueError, match="units"):
        imported.update_source(micn.SourceModel.from_array(np.ones((4, 4, 4)), unit="nm"))

    def fail(*args, **kwargs):
        raise RuntimeError("Read failed")

    monkeypatch.setattr(import_pipeline, "prepare_data", fail)
    with pytest.raises(RuntimeError, match="Read failed"):
        imported.update_source(micn.SourceModel.from_file(sources[1]))
    assert ds.volume.channels["DNA"].import_node.path == ds.surface.channels["DNA"].import_node.path
    assert handlers.stream_for_holder(ds.holder.object) is stream
    target.inputs["Affine XX"].keyframe_insert("default_value", frame=1)
    with pytest.raises(ValueError, match="animated"):
        imported.update_affine(np.diag([2, 1, 1, 1]))
    np.testing.assert_array_equal(matrix(target), before)


def test_update_label_mesh(sources):
    data = np.zeros((8, 8, 8), dtype="u2")
    data[2:6, 2:6, 2:6] = 4
    ds = micn.add_labels(data, channel_names=["Objects"])
    ch = ds.labelmask.channels["Objects"]
    node = ch.import_node
    assert isinstance(node, ImportMicroscopyMeshes)
    assert node.o.geometry.socket == node.node.outputs['Geometry']
    old = ch.import_node.path
    new = node.update_source(micn.SourceModel.from_array(data * 2, name="New"))
    assert new.path != old and ch.import_node.node == new.node
    assert ch.import_node.node == node.node and ch.name == "Objects"
    with pytest.raises(ValueError, match="IN_RAM"):
        node.update_source(data, resolution="dynamic")
    assert node.update_source(data, pixel_size=2) is node
    assert node.node.label == "New" and node.node == ch.import_node.node
    np.testing.assert_allclose(node.affine.diagonal(), [2, 2, 2, 1])
    node.update_affine(np.diag([2, 3, 4, 1]))
    np.testing.assert_array_equal(matrix(node.node).diagonal(), [2, 3, 4, 1])


def test_saved_binding_and_offline_calibration(sources, tmp_path):
    ds = shared(sources, "PATH")
    holder_name = ds.holder.object.name
    imported = ds.volume.channels["DNA"].import_node
    imported.update_source(micn.SourceModel.from_file(sources[1], name="Replacement"))
    path = str(tmp_path / "edited.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    sources[1].rename(tmp_path / "offline.tif")
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    restored = micn.Dataset.from_holder(bpy.data.objects[holder_name])
    volume = restored.volume.channels["DNA"]
    sibling = restored.surface.channels["DNA"]
    assert volume.import_node.path == str(sources[1])
    assert sibling.import_node.path == str(sources[0])
    before = matrix(sibling.import_node.node)
    volume.import_node.update_affine(np.diag([5, 5, 5, 1]))
    assert matrix(volume.import_node.node)[0, 0] == 5
    np.testing.assert_array_equal(matrix(sibling.import_node.node), before)


def test_same_file_independent_calibration(sources):
    ds = shared(sources, "IN_RAM")
    imported = ds.volume.channels["DNA"].import_node
    target = imported.node
    sibling = ds.surface.channels["DNA"].import_node.node
    bpy.context.view_layer.update()
    holder = ds.holder.object
    before = np.asarray(holder.matrix_world) @ matrix(sibling)
    source = micn.SourceModel.from_file(sources[0], name="Independent")
    source.affine[0][0] = 3
    imported.update_source(source)
    assert matrix(target)[0, 0] == pytest.approx(3)
    # A wider source can move the holder origin. Its sibling must stay
    # fixed in world coordinates after the compensating matrix shift.
    bpy.context.view_layer.update()
    np.testing.assert_allclose(np.asarray(holder.matrix_world) @ matrix(sibling), before, atol=1e-6)
    assert len(ds.volume.sources) == len(ds.surface.sources) == 1
    assert len(handlers.stream_for_holder(ds.holder.object).channels) == 2
    other = micn.Dataset()
    with other.volume() as volume:
        volume.import_grid(sources[0], name="Other")
    with pytest.raises(TypeError, match="SourceModel"):
        imported.update_source(other.volume.sources["Other"])
    assert len(ds.volume.sources) == len(ds.surface.sources) == 1
