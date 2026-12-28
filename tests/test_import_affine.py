"""Blender is the owner of the import's holder-relative affine."""
import bpy
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.nodes.geometry.import_node import MicroscopyVolumeNode
from microscopynodes.nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume, affine
from .test_dataset_state import sources


CALIBRATION = np.array([
    [-2., .25, 0., 10000000.125],
    [0., 3., -.5, -12.75],
    [0., 0., .125, 1.],
    [0., 0., 0., 1.],
])


@pytest.fixture(scope="module", autouse=True)
def isolate_legacy_groups():
    yield
    # Simulated legacy definitions occupy the canonical names in Blender's main file.
    bpy.ops.wm.read_factory_settings(use_empty=True)


def model_for(labels=False):
    data = np.zeros((6, 6, 6), dtype="u2")
    data[1:5, 1:5, 1:5] = 1
    model = micn.DatasetModel.from_array(data, affine=CALIBRATION, channel_names=["DNA"])
    model.cache_option = "TEMPORARY"
    model.channels[0].viz.volume = not labels
    model.channels[0].viz.labelmask = labels
    return model


def external_matrix(monkeypatch, obj, group):
    """Build the former group interface, including its original socket identifiers."""
    node = obj.sources["DNA"].node
    relative = affine.read(node)
    node.node_tree.name += " current"
    with monkeypatch.context() as patch:
        patch.setattr(affine, "build", lambda tree, matrix: matrix)
        node.node_tree = group.create_group()
    assert "Affine XX" not in node.inputs
    tree = obj.node_tree
    helper = tree.nodes.new("FunctionNodeCombineMatrix")
    helper.name = "channel_affine_ch_id0"
    for socket, value in zip(helper.inputs, relative.T.flat, strict=True):
        socket.default_value = value
    tree.links.new(helper.outputs[0], node.inputs["Channel Affine Matrix"])
    return helper


@pytest.mark.parametrize("labels", [False, True])
def test_local_affine_and_legacy_reload(sources, monkeypatch, labels):
    model = model_for(labels)
    ds = micn.Dataset(model)
    obj = ds.labelmask if labels else ds.volume
    group = ImportMicroscopyMeshes if labels else ImportMicroscopyVolume
    source = obj.sources["DNA"]
    node = source.node
    np.testing.assert_array_equal(source.affine, CALIBRATION)
    assert not any(n.bl_idname == "FunctionNodeCombineMatrix" for n in obj.node_tree.nodes)
    panel = node.node_tree.interface.items_tree["Affine"]
    assert panel.default_closed and len(panel.interface_items) == 12
    assert source.i.affine_xy.socket.default_value == .25
    assert not source.i.affine_xt.socket.hide
    source.affine[0, 0] = 10
    assert source.affine[0, 0] == -2
    source.i.affine_xy.socket.default_value = .5
    ds.update(model, update_data=False)
    assert source.affine[0, 1] == .5
    source.update_affine(CALIBRATION)

    obj.channels["DNA"].remove_input("Include")  # Legacy graph with animation directly on the node.
    include_id = node.inputs["Include"].identifier
    node.inputs["Include"].keyframe_insert("default_value", frame=1)
    helper = external_matrix(monkeypatch, obj, group)
    legacy = node.node_tree
    link = node.inputs["Channel Affine Matrix"].links[0]
    attached = micn.Dataset.from_holder(ds.holder.object)
    np.testing.assert_array_equal(attached.objects[obj.local_name].sources["DNA"].affine, CALIBRATION)
    assert node.node_tree == legacy and link.from_node == helper
    ds.update(model)
    assert node.node_tree != legacy
    assert node.inputs["Include"].identifier == include_id
    assert node.inputs["Include"].keyframe_delete("default_value", frame=1)
    assert not node.inputs["Channel Affine Matrix"].is_linked
    assert obj.node_tree.nodes.get("channel_affine_ch_id0") is None
    assert obj.channels["DNA"].import_node.node == node
    assert any(output.is_linked for output in node.outputs)
    np.testing.assert_array_equal(source.affine, CALIBRATION)


def test_shared_legacy_helper_and_unrelated_link(sources, monkeypatch):
    ds = micn.Dataset(model_for())
    helper = external_matrix(monkeypatch, ds.volume, ImportMicroscopyVolume)
    tree = ds.volume.node_tree
    original = ds.volume.sources["DNA"].node
    copy = tree.nodes.new("GeometryNodeGroup")
    copy.node_tree = original.node_tree
    tree.links.new(helper.outputs[0], copy.inputs["Channel Affine Matrix"])
    other = tree.nodes.new("NodeReroute")
    tree.links.new(helper.outputs[0], other.inputs[0])
    expected = affine.read(original)
    for node in (original, copy):
        affine.migrate(node, ImportMicroscopyVolume)
        np.testing.assert_array_equal(affine.read(node), expected)
    assert len(helper.outputs[0].links) == 1 and other.inputs[0].links[0].from_node == helper
    copy.inputs["Affine XY"].default_value = 8.
    assert original.inputs["Affine XY"].default_value == .25


@pytest.mark.parametrize("control", ["keyframe", "driver", "custom"])
def test_protected_legacy_transform(sources, monkeypatch, control):
    model = model_for()
    ds = micn.Dataset(model)
    helper = external_matrix(monkeypatch, ds.volume, ImportMicroscopyVolume)
    source = ds.volume.sources["DNA"]
    socket = helper.inputs[12]
    if control == "keyframe":
        socket.keyframe_insert("default_value", frame=1)
    elif control == "driver":
        socket.driver_add("default_value").driver.expression = "2"
    else:
        helper.name = "Custom transform"
    before = ds.holder.object.location.copy()
    bounds = ds.holder.dataset_intermediate_bbox.copy()

    def append():
        with ds.volume() as volume:
            micn.recipes.volume(volume, np.ones((4, 4, 4)), name="New", translate=(-100, 0, 0))

    for operation in (lambda: source.update_affine(np.eye(4)), lambda: ds.update(model), append):
        with pytest.raises(ValueError, match="animated|custom linked"):
            operation()
        assert source.node.inputs["Channel Affine Matrix"].links[0].from_node == helper
        assert ds.holder.object.location == before
        np.testing.assert_array_equal(ds.holder.dataset_intermediate_bbox, bounds)
        assert [name for name, node in ds.volume.sources.items() if node.is_bound] == ["DNA"]


def test_instance_values_survive_history_and_save(sources, tmp_path):
    ds = micn.Dataset(sources[0], cache_option="PATH", cache_path=tmp_path)
    name = ds.holder.object.name
    with ds.volume() as volume:
        second = volume.import_grid(sources[0], name="Copy")
    first = next(iter(ds.volume.sources.values()))
    assert first.node.node_tree == second.node.node_tree
    initial = first.affine
    bpy.ops.ed.undo_push(message="Before affine edit")
    second.update_affine(np.diag([2., 3., 4., 1.]))
    bpy.ops.ed.undo_push(message="After affine edit")

    def current():
        live = micn.Dataset.from_holder(bpy.data.objects[name]).volume.sources
        assert isinstance(live["Copy"].node, MicroscopyVolumeNode)
        return live

    assert bpy.ops.ed.undo() == {"FINISHED"}
    np.testing.assert_array_equal(current()["Copy"].affine, initial)
    assert bpy.ops.ed.redo() == {"FINISHED"}
    second = current()["Copy"]
    assert second.affine[1, 1] == 3.
    socket = second.i.affine_xy.socket
    for frame, value in [(1, .25), (2, .5)]:
        socket.default_value = value
        socket.keyframe_insert("default_value", frame=frame)
    path = str(tmp_path / "affines.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=False)
    sources[0].rename(tmp_path / "offline.tif")
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    for frame, value in [(1, .25), (2, .5)]:
        bpy.context.scene.frame_set(frame)
        assert current()["Copy"].affine[0, 1] == value
        np.testing.assert_array_equal(next(iter(current().values())).affine, initial)


def test_legacy_and_panel_placement_after_origin_shift(sources, monkeypatch):
    from mathutils import Vector

    model = model_for()
    model.channels[0].source.affine[0][3] = 15.
    model.channels[0].viz.surface = True
    ds = micn.Dataset(model)
    raw = ds.volume.sources["DNA"]
    sibling = ds.surface.sources["DNA"]

    def world_bounds():
        obj = ds.volume.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return np.array([obj.matrix_world @ Vector(v) for v in obj.bound_box])

    before = world_bounds()
    assert np.all(np.ptp(before, axis=0) > 0)
    external_matrix(monkeypatch, ds.volume, ImportMicroscopyVolume)
    np.testing.assert_allclose(world_bounds(), before, atol=1e-5)
    origin = ds.holder.dataset_intermediate_bbox[0].copy()
    extra = micn.SourceModel.from_array(np.ones((4, 4, 4)), name="New")
    extra.affine[0][3] = -20.
    with ds.surface() as obj:
        micn.recipes.surface(obj, extra)
    assert ds.holder.dataset_intermediate_bbox[0][0] < origin[0]
    np.testing.assert_allclose(raw.affine, sibling.affine)
    np.testing.assert_allclose(raw.affine, model.channels[0].source.affine)
    np.testing.assert_allclose(world_bounds(), before, atol=1e-5)
