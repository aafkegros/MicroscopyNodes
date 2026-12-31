"""Blender-side label imports, independent of the dataset recipes."""
import bpy
import numpy as np
import pytest
import tifffile

import microscopynodes as micn
from microscopynodes.importing.node_updates import settings_request
from microscopynodes.importing.pipeline import run_import
from microscopynodes.streaming import handlers
from microscopynodes.ui.node_menus.geometry_ops import _initialize_import
from .test_dataset_state import sources


def add_node(obj, path, backend="auto"):
    node = obj.node_tree.nodes.new("MicroscopyLabelmaskNode")
    _initialize_import(node)
    node.cache_option = "IN_RAM"
    node.file_path = str(path)
    node.mesher = backend
    run_import(settings_request(node))
    return node


def labels(tmp_path):
    path = tmp_path / "labels.tif"
    data = np.zeros((12, 12, 12), dtype="u2")
    data[2:5, 2:5, 2:5] = 17
    data[7:10, 7:10, 7:10] = 900
    tifffile.imwrite(path, data, imagej=True, metadata={"axes": "ZYX"})
    return path


def evaluate(obj):
    bpy.context.view_layer.update()
    return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data


@pytest.mark.parametrize("backend", ["auto", "zmesh"])
def test_standalone_label(sources, tmp_path, backend):
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        tree = obj.node_tree
    node = add_node(obj, labels(tmp_path), backend)
    assert node.requested_settings == node.applied_settings
    assert "Normalized" not in node.inputs
    holder = node.inputs["Holder"].default_value
    assert holder == ds.holder.object
    assert not any(o.get("_MiN_label_helper") for o in bpy.data.objects)
    assert len(holder.data.polygons)
    points = tree.nodes.new("GeometryNodeInstancesToPoints")
    vertices = tree.nodes.new("GeometryNodePointsToVertices")
    tree.links.new(node.outputs["Geometry"], points.inputs[0])
    tree.links.new(points.outputs[0], vertices.inputs[0])
    tree.links.new(vertices.outputs[0], tree.nodes["Group Output"].inputs[0])
    instances = evaluate(obj.object)
    assert sorted(v.value for v in instances.attributes["oid"].data) == [17, 900]
    realize = tree.nodes.new("GeometryNodeRealizeInstances")
    tree.links.new(node.outputs["Geometry"], realize.inputs["Geometry"])
    tree.links.new(realize.outputs[0], tree.nodes["Group Output"].inputs[0])
    mesh = evaluate(obj.object)
    assert len(mesh.polygons) == len(holder.data.polygons)
    assert {v.value for v in mesh.attributes["oid"].data} == {17, 900}
    # The crop is calibrated in source coordinates, then the node affine applies once.
    node.inputs["Grid Origin"].default_value = (2, 3, 5)
    node.inputs["Voxel Size"].default_value = (3, 2, 4)
    node.inputs["Affine XX"].default_value = 2
    node.inputs["Affine XT"].default_value = 7
    mesh = evaluate(obj.object)
    x = [v.co.x for v in mesh.vertices]
    original = [v.co.x for v in holder.data.vertices]
    np.testing.assert_allclose([min(x), max(x)], (np.array([min(original), max(original)]) * 3 + 2) * 2 + 7)
    node.inputs["Include"].default_value = False
    assert not evaluate(obj.object).vertices


def test_saved_mixed_label(sources, tmp_path):
    ds = micn.Dataset(sources[0], cache_option="IN_RAM")
    obj = ds.volume
    node = add_node(obj, labels(tmp_path))
    holder = ds.holder.object
    name, tree, count = holder.name, obj.node_tree.name, len(holder.data.vertices)
    assert count > 1
    blend = str(tmp_path / "mixed.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend)
    bpy.ops.wm.open_mainfile(filepath=blend)
    holder = bpy.data.objects[name]
    node = next(n for n in bpy.data.node_groups[tree].nodes if n.bl_idname == "MicroscopyLabelmaskNode")
    assert node.inputs["Holder"].default_value == holder
    assert len(holder.data.polygons) and len(holder.data.vertices) == count
    assert handlers.stream_for_holder(holder) is None
    assert not handlers.restart_reader()
    stream = handlers.stream_for_holder(holder)
    assert {c.product for c in stream.channels} == {"grid", "label_mesh"}
    assert node.inputs["Holder"].default_value.data.polygons
    assert len(holder.data.vertices) == count


def test_replacement_and_removal(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        tree = obj.node_tree
    node = add_node(obj, labels(tmp_path))
    old_name = ds.holder.object.data.name
    node.mesher = "zmesh"
    node.mesh_resolution = 1
    run_import(settings_request(node))
    assert node.applied_settings == node.requested_settings
    assert node.inputs["Mesher"].default_value == "zmesh"
    assert old_name not in bpy.data.meshes
    tree.nodes.remove(node)
    handlers._refresh_scene(bpy.context.scene)
    assert not ds.holder.object.data.polygons
    assert handlers.stream_for_holder(ds.holder.object) is None


def test_file_switch(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        pass
    node = add_node(obj, labels(tmp_path))
    node.cache_option = "PATH"
    node.cache_path = str(tmp_path)
    node["resolution"] = 0
    run_import(settings_request(node))
    assert not ds.holder.object.data.polygons
    assert node.inputs["Source"].default_value == "Files"
    assert node.requested_settings == node.applied_settings
    node.cache_option = "IN_RAM"
    run_import(settings_request(node))
    assert node.inputs["Holder"].default_value.data.polygons


def test_label_only_restart_and_offline_array(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        tree = obj.node_tree
    path = labels(tmp_path)
    add_node(obj, path)
    other = add_node(obj, path)
    from microscopynodes.objects.sources import wrap_import
    wrap_import(other).update_source(np.full((8, 8, 8), 3, "u2"))
    name, tree_name, offline = ds.holder.object.name, tree.name, other.name
    assert ds.holder.object.get(ds.holder.PACKED)
    blend = str(tmp_path / "labels.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend)
    bpy.ops.wm.open_mainfile(filepath=blend)
    tree = bpy.data.node_groups[tree_name]
    other = tree.nodes[offline]
    holder = other.inputs["Holder"].default_value
    assert handlers.can_restart_reader(bpy.context)
    assert handlers.restart_reader()
    stream = handlers.stream_for_holder(bpy.data.objects[name])
    assert len(stream.channels) == 1
    assert other.inputs["Holder"].default_value == holder
    assert "offline" in other.import_error
    slot = other.inputs["Mesh Slot"].default_value
    assert {v.value for v, i in zip(holder.data.attributes["oid"].data,
                                     holder.data.attributes["_MiN_label_slot"].data) if i.value == slot} == {3}


def test_failure_keeps_geometry(sources, tmp_path):
    from microscopynodes.objects.sources import wrap_import
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        tree = obj.node_tree
    node = add_node(obj, labels(tmp_path))
    sink = tree.nodes.new("GeometryNodeRealizeInstances")
    tree.links.new(node.outputs["Geometry"], sink.inputs[0])
    holder = node.inputs["Holder"].default_value
    before = node.applied_settings
    with pytest.raises(ValueError, match="non-negative"):
        wrap_import(node).update_source(np.full((8, 8, 8), -1, "i4"))
    assert holder == node.inputs["Holder"].default_value
    assert node.applied_settings == before and sink.inputs[0].is_linked


def test_copy_split_and_rejoin(sources, tmp_path):
    ds = micn.Dataset()
    with ds.multichannel("Labels") as obj:
        tree = obj.node_tree
    node = add_node(obj, labels(tmp_path))
    slot = node.inputs["Mesh Slot"].default_value
    other = tree.nodes.new(node.bl_idname)
    for key in ("_MiN_source_id", "_MiN_binding_id"):
        other[key] = node[key]
    for key in ("Holder", "Source", "Scale Mode", "Mesher", "original_path"):
        other.inputs[key].default_value = node.inputs[key].default_value
    stream = handlers.stream_for_holder(ds.holder.object)
    stream.refresh(interactive=False)
    assert other.inputs["Mesh Slot"].default_value == slot
    other.inputs["Mesher"].default_value = "zmesh"
    stream.refresh(interactive=False)
    assert node.inputs["Mesh Slot"].default_value == slot
    distinct = other.inputs["Mesh Slot"].default_value
    assert distinct != slot
    other.inputs["Mesher"].default_value = node.inputs["Mesher"].default_value
    stream.refresh(interactive=False)
    assert other.inputs["Mesh Slot"].default_value == slot
    assert {v.value for v in ds.holder.object.data.attributes["_MiN_label_slot"].data} == {slot}


def test_frame_changes_and_partial_reload(sources, tmp_path):
    scene = bpy.context.scene
    scene.frame_set(0)
    ds = micn.Dataset(sources[0])
    path = tmp_path / "moving.tif"
    data = np.zeros((3, 12, 12, 12), dtype="u2")
    data[0, 2:6, 2:6, 2:6] = 900
    data[1, 4:8, 4:8, 4:8] = 17
    tifffile.imwrite(path, data, imagej=True, metadata={"axes": "TZYX"})
    with ds.multichannel("Independent") as obj:
        pass
    node = add_node(obj, path)
    holder = node.inputs["Holder"]
    assert {v.value for v in holder.default_value.data.attributes["oid"].data} == {900}
    ds.update(micn.DatasetModel.from_file(sources[0], cache_option="TEMPORARY"))
    assert ds.holder.object.get(ds.holder.PACKED)
    scene.frame_set(1)
    assert {v.value for v in holder.default_value.data.attributes["oid"].data} == {17}
    scene.frame_set(2)
    assert not holder.default_value.data.vertices


def test_mixed_faces_and_user_data(sources):
    from microscopynodes.io.mesher import LabelMesh
    from microscopynodes.streaming.label_meshes import _build_mesh
    result = LabelMesh(
        np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0]], "f4"),
        np.array([[1, 4, 2]], "i4"), np.array([[0, 1, 2, 3]], "i4"),
        np.full(5, 2**24 + 1, dtype="i4"),
    )
    mesh, _ = _build_mesh([], {1: result})
    assert [tuple(p.vertices) for p in mesh.polygons] == [(1, 4, 2), (0, 1, 2, 3)]
    assert len(mesh.edges) == 6 and mesh.attributes["oid"].data[0].value == 2**24 + 1
    from microscopynodes.streaming.label_meshes import pack_labels
    user = bpy.data.objects.new("Annotation", mesh)
    bpy.context.scene.collection.objects.link(user)
    mesh.attributes.new("user_data", "FLOAT", "POINT")
    with pytest.raises(ValueError, match="customized"):
        pack_labels(user, [], [], [])
    assert user.data == mesh
    with pytest.raises(ValueError, match="vertex index"):
        _build_mesh([], {1: result._replace(triangles=np.array([[1, 2, 8]], "i4"))})


def test_recipe_shares_opening_and_preserves_shader(sources, tmp_path):
    model = micn.DatasetModel.from_file(labels(tmp_path), cache_option="IN_RAM",
                                        volume=True, labelmask=True)
    ds = micn.Dataset(model)
    raw, = ds.volume.sources.values()
    mask, = ds.labelmask.sources.values()
    assert mask.node.bl_idname == "MicroscopyLabelmaskNode"
    assert mask.is_ram and raw.is_ram
    assert mask.node["_MiN_binding_id"] == raw.node["_MiN_binding_id"]
    assert mask.node.inputs["Holder"].default_value.data.polygons
    entry, = ds.labelmask.channels.values()
    entry.shader.color_lut.color_ramp.elements[0].color[0] = .42
    mask.node.mesher = "zmesh"
    mask.apply_settings()
    assert entry.shader.color_lut.color_ramp.elements[0].color[0] == pytest.approx(.42)
    assert raw.is_ram and mask.applied_settings.mesher == "zmesh"
    ds.update(model, update_settings=False)
    assert entry.shader.color_lut.color_ramp.elements[0].color[0] == pytest.approx(.42)
    assert mask.applied_settings.mesher == "zmesh"


def test_literal_parameters_and_cache_keys(sources, tmp_path):
    ds = micn.Dataset()
    path = labels(tmp_path)
    with ds.multichannel("Labels") as obj:
        live = obj.import_labelmask(path, mesher="openvdb", adaptivity=.125)
        cached = obj.import_labelmask(path, mesher="zmesh", reduction_factor=3, max_error=.5,
                                      cache_option="PATH", cache_path=tmp_path)
    assert live.resolution == "dynamic" and live.applied_settings.mesh_parameters == {"adaptivity": .125}
    channel, = handlers.stream_for_holder(ds.holder.object).channels
    assert "2 labels" in channel.scale_label
    assert channel.key[-1] == ("openvdb", (("adaptivity", .125),))
    assert cached.applied_settings.mesh_parameters == {"reduction_factor": 3, "max_error": .5}
    assert len(list(tmp_path.rglob("*.obj"))) == 1
    cached.node.adaptivity = .75
    assert cached.requested_settings == cached.applied_settings
    cached.node.max_error = 1.
    cached.apply_settings()
    assert len(list(tmp_path.rglob("*.obj"))) == 2
    cached.node.max_error = .5
    cached.apply_settings()
    assert len(list(tmp_path.rglob("*.obj"))) == 2
    cached.update_storage(cache_option="IN_RAM", resolution="dynamic")
    assert cached.applied_settings.mesher == "zmesh"
    assert cached.applied_settings.max_error == .5
    assert live.applied_settings.adaptivity == .125


def test_label_array_parameters(sources):
    labels = np.zeros((2, 8, 8, 8), dtype="u2")
    labels[:, 2:6, 2:6, 2:6] = 9
    ds = micn.add_labels(labels, channel_axis=0, cache_option="IN_RAM", resolution=0,
                         mesher=["openvdb", "zmesh"], adaptivity=[.25, None],
                         reduction_factor=[None, 2], max_error=[None, .5])
    first, second = ds.labelmask.sources.values()
    assert first.applied_settings.mesh_parameters == {"adaptivity": .25}
    assert second.applied_settings.mesh_parameters == {"reduction_factor": 2, "max_error": .5}
    assert first.resolution == second.resolution == 0
    with pytest.raises(ValueError, match="one value per channel"):
        micn.DatasetModel.from_labels(labels, channel_axis=0, mesher=["zmesh"])
    with pytest.raises(ValueError, match="adaptivity"):
        micn.DatasetModel.from_labels(labels, channel_axis=0, adaptivity=1.1)


def test_duplicate_controls_survive_reopen(sources, tmp_path):
    from microscopynodes.blender.modifiers import get_min_gn

    ds = micn.Dataset()
    with ds.multichannel("First") as first:
        original = first.import_labelmask(labels(tmp_path), name="Mask", mesher="openvdb", adaptivity=.125)
    with ds.multichannel("Second") as second:
        pass
    get_min_gn(second.object).node_group = first.node_tree.copy()
    duplicate = second.sources["Mask"]
    slot = original.node.inputs["Mesh Slot"].default_value
    assert duplicate.node.inputs["Mesh Slot"].default_value == slot
    duplicate.node.mesher = "zmesh"
    duplicate.node.reduction_factor = 4
    duplicate.node.max_error = .75
    duplicate.apply_settings()
    assert original.node.inputs["Mesh Slot"].default_value == slot
    assert duplicate.node.inputs["Mesh Slot"].default_value != slot
    holder = ds.holder.object.name
    blend = str(tmp_path / "duplicate.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend)
    bpy.ops.wm.open_mainfile(filepath=blend)
    ds = micn.Dataset.from_holder(bpy.data.objects[holder])
    original = ds.objects["First"].sources["Mask"]
    duplicate = ds.objects["Second"].sources["Mask"]
    assert original.applied_settings.mesh_parameters == {"adaptivity": .125}
    assert duplicate.applied_settings.mesh_parameters == {"reduction_factor": 4, "max_error": .75}
    assert not handlers.restart_reader()
    for raw in (original, duplicate):
        assert raw.requested_settings == raw.applied_settings
        assert raw.node.inputs["Holder"].default_value.data.polygons


def test_label_render_waits_for_current_frame(sources, tmp_path):
    scene = bpy.context.scene
    scene.frame_set(0)
    data = np.zeros((2, 8, 8, 8), "u2")
    data[0, 2:6, 2:6, 2:6] = 4
    data[1, 3:6, 3:6, 3:6] = 42
    ds = micn.add_labels(data, axes_order="tzyx", cache_option="IN_RAM")
    source, = ds.labelmask.sources.values()
    channel, = handlers.stream_for_holder(ds.holder.object).channels
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.frame_start, scene.frame_end = 0, 1
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.filepath = str(tmp_path / "render-")
    rendered = []

    def capture(scene, *_):
        holder = source.node.inputs["Holder"].default_value
        rendered.append((scene.frame_current, holder.data.attributes["oid"].data[0].value, channel.pending))

    bpy.app.handlers.render_post.append(capture)
    try:
        bpy.ops.render.render(animation=True)
    finally:
        bpy.app.handlers.render_post.remove(capture)
    assert rendered == [(0, 4, None), (1, 42, None)]


def test_holder_keeps_grid_and_other_label_slots(sources, tmp_path):
    ds = micn.Dataset()
    path = labels(tmp_path)
    with ds.multichannel("Mixed") as obj:
        grid = obj.import_grid(path)
        first = obj.import_labelmask(path)
        second = obj.import_labelmask(np.full((8, 8, 8), 42, "u2"))
    holder = ds.holder.object
    tree = obj.node_tree
    realize = tree.nodes.new("GeometryNodeRealizeInstances")
    tree.links.new(realize.outputs[0], tree.nodes["Group Output"].inputs[0])

    def ids(mask):
        tree.links.new(mask.node.outputs["Geometry"], realize.inputs[0])
        return {v.value for v in evaluate(obj.object).attributes["oid"].data}

    assert ids(first) == {17, 900}
    assert ids(second) == {42}
    assert grid.node.inputs["Vertex Offset"].default_value == 0
    before = np.array([v.co[:] for v in holder.data.vertices[:12**3//3]])
    first.update_source(np.full((6, 6, 6), 13, "u2"))
    assert ids(first) == {13}
    assert ids(second) == {42}
    np.testing.assert_array_equal([v.co[:] for v in holder.data.vertices[:12**3//3]], before)
    grid.update_source(np.ones((6, 6, 6), "u2"))
    assert ids(first) == {13}
    assert ids(second) == {42}


def test_reload_pre_holder_label_group(sources, tmp_path):
    ds = micn.Dataset()
    path = labels(tmp_path)
    with ds.multichannel("Labels") as obj:
        mask = obj.import_labelmask(path)
    node = mask.node
    tree = obj.node_tree
    sink = tree.nodes.new("GeometryNodeRealizeInstances")
    tree.links.new(node.outputs["Geometry"], sink.inputs[0])
    old = node.node_tree
    slot = old.interface.items_tree["Mesh Slot"]
    old.interface.remove(slot)
    old.interface.new_socket(name="Mesh Helper", in_out="INPUT", socket_type="NodeSocketObject")
    try:
        mask.update_source(path)
        assert node.node_tree != old
        assert node.inputs["Mesh Slot"].default_value > 0
        assert sink.inputs[0].links[0].from_node == node
        assert ds.holder.object.data.polygons
    finally:
        if not old.users:
            bpy.data.node_groups.remove(old)
