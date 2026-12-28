"""Construction helpers operate on live trees, independent of an import recipe."""
import bpy
import numpy as np
import pytest
from nodebpy.builder import FloatSocketGrid, ShaderSocket

import microscopynodes as micn
from microscopynodes.nodes.geometry import builders as geometry
from microscopynodes.nodes.shader import builders as shaders
from microscopynodes.nodes.shader.histogram import draw_histogram, update_histogram
from .test_dataset_state import sources


def test_surface_from_live_grid_keeps_downstream_links(sources):
    with micn.Dataset().surface() as surface:
        raw = surface.import_grid(sources[0], name="DNA")
        node = raw.node
        key = node["_MiN_source_id"]
        anchor = geometry.slice_anchor(node, key, enabled=False)
        mesh = geometry.grid_to_mesh(FloatSocketGrid(anchor), identifier=key, threshold=.42)
        entry = surface.add_channel("Outline", mesh=mesh.o.mesh)
        entry.expose_input("Cutoff", mesh.i.threshold)

    tree = surface.node_tree
    target = anchor.node.inputs[0]
    for enabled in (True, False):
        geometry.configure_slicing(node, key, target, surface.dataset.slicecube.object, enabled)
        assert (tree.nodes.get("SLICE_CUBE_" + key) is not None) == enabled
        assert mesh.i.grid.socket.links[0].from_socket == anchor
        assert entry.inputs["Cutoff"].value == pytest.approx(.42)
    # A user edit to the managed connection itself also takes precedence.
    reroute = tree.nodes.new("NodeReroute")
    tree.links.new(raw.o.grid.socket, reroute.inputs[0])
    tree.links.new(reroute.outputs[0], target)
    geometry.configure_slicing(node, key, target, surface.dataset.slicecube.object, True)
    assert target.links[0].from_node == reroute
    assert tree.nodes.get("SLICE_CUBE_" + key) is None


def test_branch_build_and_bind_are_independent(sources):
    ds = micn.Dataset(sources[0])
    attached = micn.Dataset.from_holder(ds.holder.object)
    tree = ds.volume.material.node_tree
    add = tree.nodes["Add Shaders"]
    original = add.inputs[0].links[0].from_socket
    count = len(add.inputs)
    frame = shaders.branch_frame(tree, name="Test", identifier="test", bundle_socket="example")
    shader = shaders.volume_branch(frame, name="Test", identifier="test", slot=0, style=micn.VolumeShader(), low=.12, high=.8)
    assert isinstance(shader, ShaderSocket) and not shader.socket.is_linked
    assert shader.node.parent == frame
    assert count == 1
    slot = shaders._available_slot(add)
    tree.links.new(shader.socket, add.inputs[slot])
    assert add.inputs[0].links[0].from_socket == original
    assert add.inputs[1].links[0].from_socket == shader.socket
    attached_add = attached.volume.material.node_tree.nodes["Add Shaders"]
    assert len(attached_add.inputs) == len(add.inputs) == count + 1
    assert add.inputs[1].links[0].from_socket == shader.socket


def test_histogram_refresh_preserves_live_node(sources):
    tree = bpy.data.node_groups.new("Histogram test", "ShaderNodeTree")
    node = draw_histogram([0, 1, 0], tree=tree, location=(23, 45))
    node.name = "[Histogram_test]"
    node.label = "My distribution"
    link_target = tree.nodes.new("ShaderNodeMath").inputs[0]
    tree.links.new(node.outputs["Value"], link_target)
    for data in (np.arange(512), np.zeros(5), [1, 0, 2]):
        update_histogram(tree, "test", data)
        assert tree.nodes[node.name] == node
        assert node.label == "My distribution" and node.location[:] == (23, 45)
        assert link_target.links[0].from_node == node
        heights = [point.location.y for point in node.mapping.curves[0].points]
        assert len(heights) <= 300 and np.isfinite(heights).all()
        assert max(heights) == pytest.approx(float(np.any(data)))
    tree.nodes.remove(node)
    update_histogram(tree, "test", [1])
    assert len(tree.nodes) == 1


def test_label_mask_slicing_keeps_object_colors(sources):
    labels = np.zeros((8, 8, 8), dtype="uint16")
    labels[2:6, 2:6, 2:6] = 1
    model = micn.DatasetModel.from_labels(labels, channel_names=["Objects"])
    model.slice_cube_mode = "GEOMETRY"
    ds = micn.Dataset(model)
    channel = ds.labelmask.channels["Objects"]
    tree = ds.labelmask.node_tree
    anchor = tree.nodes[f"SLICE_OUTPUT_{channel.import_node.node['_MiN_source_id']}"]
    mask = anchor.inputs[0].links[0].from_node
    assert mask.node_tree == micn.nodes.geometry.MaskMesh.create_group()
    remap = channel.shader.color_lut.inputs[0].links[0].from_node
    assert remap.node_tree == micn.nodes.shader.RemapObjectID.create_group()
    assert remap.inputs["# Objects"].default_value == 1

    from nodebpy import geometry as g

    with ds.labelmask() as obj:
        custom = obj.add_channel("Custom", mesh=g.Cube().o.mesh)
        assert not custom.shader.color_lut.inputs["Fac"].is_linked
        with pytest.raises(TypeError, match="array"):
            obj.import_grid(ds.labelmask.sources["Objects"])
    model.slice_cube_mode = "SHADER"
    ds.update(model, update_data=False)
    assert not custom.shader.color_lut.inputs["Fac"].is_linked
    assert anchor.inputs[0].links[0].from_node == channel.import_node.node
    assert channel.shader.color_lut.inputs[0].links[0].from_node == remap


@pytest.mark.parametrize("kind", ["volume", "surface", "labelmask"])
def test_only_gui_can_add_empty_channel(sources, kind):
    ds = micn.Dataset()
    with getattr(ds, kind)() as obj:
        argument = "grid" if kind == "volume" else "mesh"
        with pytest.raises(TypeError, match=argument):
            obj.add_channel("Spare")
        with pytest.raises(TypeError, match="Expected a nodebpy"):
            obj.add_channel("Spare", **{argument: None})
        assert not obj.channels
        assert not any(s.is_linked for s in obj.material.node_tree.nodes["Add Shaders"].inputs)

    bpy.context.view_layer.objects.active = obj.object
    nodes = set(obj.node_tree.nodes)
    assert bpy.ops.microscopynodes.add_empty_channel(kind="GRID" if kind == "volume" else "MESH") == {"FINISHED"}
    assert set(obj.node_tree.nodes) == nodes
    attached = micn.Dataset.from_holder(ds.holder.object)
    channel = getattr(attached, kind).channels["Channel 0"]
    assert isinstance(channel, micn.VolumeChannel if kind == "volume" else micn.MeshChannel)
    target = obj.node_tree.nodes["Channel Bundle"].inputs[channel.name]
    assert not target.is_linked and channel.import_node is None
    assert channel.shader.frame["_MiN_bundle_socket"] == target.identifier
    assert channel.shader.slot == 0


def test_sparse_file_channels_and_derived_outputs(sources, tmp_path):
    import tifffile

    path = tmp_path / "sparse.tif"
    tifffile.imwrite(path, np.arange(16 * 4**3, dtype="uint16").reshape(4, 16, 4, 4),
                     imagej=True, metadata={"axes": "ZCYX"}, photometric="minisblack")
    raw = micn.SourceModel.from_file(path, channel=15, name="Signal")
    ds = micn.Dataset(channels=[raw])
    signal = ds.volume.channels["Signal"]
    add = signal.shader.node_tree.nodes["Add Shaders"]
    assert signal.import_node.channel_index == 15
    assert len(add.inputs) == 1 and signal.shader_slot == 0
    with ds.multichannel("Masked") as obj:
        grid = obj.import_grid(path, channel=15).o.grid
        for index in (3, 5, 9):
            mask = obj.import_grid(path, channel=index)
            grid = micn.nodes.geometry.MaskGrid(
                grid=grid, with_="Grid", mask=mask.o.grid, holder=ds.holder.object,
            ).o.inside_mask
        result = obj.add_channel("Result", grid=grid)
    assert len(obj.sources) == 4 and result.import_node is None
    assert len(obj.material.node_tree.nodes["Add Shaders"].inputs) == 1
    assert result.shader_slot == 0


def test_manual_shader_and_missing_branch(sources):
    ds = micn.Dataset(sources[0])
    original, = ds.volume.channels.values()
    tree = original.shader.node_tree
    add = tree.nodes["Add Shaders"]
    manual = tree.nodes.new("ShaderNodeVolumeAbsorption")
    tree.links.new(manual.outputs[0], add.inputs[0])
    assert original.shader_slot is None
    with ds.volume() as obj:
        second = obj.add_channel("Second", grid=original.grid)
    assert second.shader_slot == 1
    assert add.inputs[0].links[0].from_node == manual
    tree.links.remove(add.inputs[0].links[0])
    with ds.volume() as obj:
        third = obj.add_channel("Third", grid=original.grid)
    assert len(add.inputs) == 2 and third.shader_slot == 0
    assert second.shader_slot == 1 and original.shader_slot is None
