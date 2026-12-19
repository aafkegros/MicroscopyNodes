"""Public microscopy groups share Blender definitions and native nodebpy accessors."""
from types import SimpleNamespace
from typing import get_type_hints

import bpy
import pytest
from nodebpy import TreeBuilder
from nodebpy.builder import (
    CustomGeometryGroup, CustomShaderGroup, FloatSocketGrid, GeometrySocket, ShaderSocket, SocketAccessor,
)

import microscopynodes as micn
from microscopynodes.handle_blender_structs.node_handling import insert_slicing, remove_slicing
from microscopynodes.min_nodes import geo_nodes, node_group, shader_nodes
from microscopynodes.nodes import geometry as mg, shader as ms
from .test_dataset_state import sources


@pytest.mark.parametrize("namespace, builder, base", [
    (mg, TreeBuilder.geometry, CustomGeometryGroup),
    (ms, TreeBuilder.shader, CustomShaderGroup),
])
def test_native_socket_interfaces(namespace, builder, base):
    assert micn.nodes.geometry is mg and micn.nodes.shader is ms
    with builder("Microscopy socket interfaces", arrange=None):
        for name in namespace.__all__:
            group = getattr(namespace, name)
            assert issubclass(group, base)
            node = group(None, 0, (1, 1, 1), "data") if group is mg.PackedVolume else group()
            assert node.node_tree == group.create_group()
            for accessor, hints, sockets in (
                (node.i, group._Inputs, node.node.inputs),
                (node.o, group._Outputs, node.node.outputs),
            ):
                assert isinstance(accessor, SocketAccessor)
                if group is ms.AddShaders and hints is group._Inputs:
                    assert len(sockets) == 10
                    assert all(isinstance(accessor[i], ShaderSocket) for i in range(len(sockets)))
                    continue
                typed = get_type_hints(hints)
                assert len(typed) == len(sockets), name
                for index, (attr, expected) in enumerate(typed.items()):
                    value = getattr(accessor, attr)
                    assert isinstance(value, expected), (name, attr, type(value))
                    assert value.socket == accessor[index].socket == sockets[index], (name, attr)


def test_native_group_reuse():
    definition = mg.MaskGrid.create_group()
    assert mg.MaskGrid.create_group() == definition
    with TreeBuilder.geometry("Microscopy group reuse", arrange=None):
        first = mg.MaskGrid(mask_resolution=0.25)
        second = mg.MaskGrid(mask_resolution=0.5)
        assert first.node != second.node
        assert first.node_tree == second.node_tree == definition
        assert first.i.mask_resolution.socket.default_value == 0.25
        assert second.i.mask_resolution.socket.default_value == 0.5
        assert first.o.inside_mask.socket == first.o["Inside Mask"].socket
        assert isinstance(first.o.outside_mask, FloatSocketGrid)
        projected = mg.ProjectGridToMesh(grid=first.o.inside_mask)
        assert isinstance(projected.i.grid, FloatSocketGrid)
        assert isinstance(projected.o.mesh, GeometrySocket)


def test_reuse_renamed_import(sources):
    ds = micn.open(sources[0])
    source = next(iter(ds.sources.values()))
    entry = ds.volume.bundle[source.name]
    raw = entry.import_node
    raw.name = "My renamed input"
    raw.node_tree.name = "Custom import definition"
    raw.inputs["Include"].default_value = False
    raw.inputs["Include"].keyframe_insert("default_value", frame=0)
    tree = ds.volume.node_tree
    original = (len(tree.nodes), len(bpy.data.node_groups), len(tree.links))
    link = raw.inputs["Channel Affine Matrix"].links[0].from_socket
    for handle in (ds, micn.Dataset.from_holder(ds.holder.object)):
        with handle.volume() as volume:
            wrapped = volume.import_grid(source)
            assert type(wrapped) is mg.ImportMicroscopyVolume
            assert wrapped.node == raw
            assert wrapped.node_tree == raw.node_tree
            assert wrapped.i.channel_affine_matrix.socket.links[0].from_socket == link
            assert not wrapped.i.include.socket.default_value
            assert isinstance(wrapped.o.grid, FloatSocketGrid)
            assert isinstance(wrapped.o.volume, GeometrySocket)
            assert wrapped.o.grid.socket == wrapped.o["Grid"].socket
        assert (len(tree.nodes), len(bpy.data.node_groups), len(tree.links)) == original
    assert raw.inputs["Include"].keyframe_delete("default_value", frame=0)


def test_reject_incompatible_import(sources):
    ds = micn.open(sources[0])
    source = next(iter(ds.sources.values()))
    raw = ds.volume.bundle[source.name].import_node
    raw.node_tree = mg.MaskGrid.create_group()
    with pytest.raises(ValueError, match="Include"):
        with ds.volume() as volume:
            volume.import_grid(source)
    assert raw.node_tree == mg.MaskGrid.create_group()


def test_geometry_menu_and_lookup():
    # Capture the menu operators without needing a visible Blender node editor.
    rows = []

    def operator(identifier, *, text):
        row = SimpleNamespace(identifier=identifier, text=text)
        rows.append(row)
        return row

    menu = SimpleNamespace(layout=SimpleNamespace(operator=operator))
    for category in (geo_nodes.annotation, geo_nodes.combine_channels, geo_nodes.masking,
                     geo_nodes.measure, geo_nodes.process, geo_nodes.utilities):
        rows.clear()
        category.CLASSES[0].draw(menu, None)
        groups = [row for row in rows if row.identifier == "microscopynodes.add_geometry_node_group"]
        assert [row.text for row in groups] == [group._name for group in category.MENU_GROUPS]
        for row, group in zip(groups, category.MENU_GROUPS):
            assert row.node_name == row.text
            assert node_group(row.node_name) == group.create_group()
    assert [g._name for g in geo_nodes.annotation.MENU_GROUPS] == [
        "Scale Grid", "Scale Bar (dynamic)", "Scale Bar (Rigid)", "Time Annotation",
        "Align Text To Active Camera",
    ]
    assert mg.MicroscopyGridToPoints not in geo_nodes.utilities.MENU_GROUPS
    for group in (mg.GridVerts, mg.ScaleBox, mg.Crosshatch, mg.HolderBundleInputs, mg.MicroscopyGridToPoints):
        assert node_group(group._name) == group.create_group()
    for name, group in shader_nodes.NODE_GROUPS.items():
        assert node_group(name) == group.create_group()
    assert node_group("Unknown group") is None


def test_shader_variants_and_links():
    with TreeBuilder.shader("Shader variants", arrange=None):
        alpha = ms.VolumeAlpha(alpha_mode="Constant Alpha")
        shading = ms.MicroscopyShading(alpha=alpha.o.alpha,
                                        alpha_intensity_coupling=alpha.o.alpha_intensity_coupling)
        assert shading.i.alpha.socket.links[0].from_node == alpha.node
        assert alpha.i.alpha_mode.socket.default_value == "Constant Alpha"
        for count in (1, 2, 5, 10):
            add = ms.AddShaders(count=count, shaders=[shading.o.shader])
            assert add.node_tree == ms.AddShaders.create_group(count)
            assert len(add.node.inputs) == count
            assert add.i[0].socket.links[0].from_node == shading.node
            assert add.o.shader.socket == add.node.outputs["Shader"]
            assert sum(n.type == "ADD_SHADER" for n in add.node_tree.nodes) == count - 1
        with pytest.raises(ValueError, match="Unknown shader math operation"):
            ms.ElementWiseCompare.create_group("INVALID")
        assert "Element-wise INVALID" not in bpy.data.node_groups
        for op in ("LESS_THAN", "GREATER_THAN"):
            compare = ms.ElementWiseCompare(op)
            assert compare.node_tree == ms.ElementWiseCompare.create_group(op)
            assert [n.operation for n in compare.node_tree.nodes if n.type == "MATH"] == [op] * 3


@pytest.mark.parametrize("group", [ms.MicroscopyShading, ms.NormalizeLuminance, ms.VolumeAlpha])
def test_legacy_shader_definition_keeps_users(group):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    old = bpy.data.node_groups.new(group._name, "ShaderNodeTree")
    old.interface.new_socket("Legacy", in_out="INPUT", socket_type="NodeSocketFloat")
    with TreeBuilder.shader("Existing shader", arrange=None) as tree:
        instance = tree.tree.nodes.new("ShaderNodeGroup")
        instance.node_tree = old
        instance.inputs[0].default_value = 0.25
        current = group.create_group()
        assert current != old and group().node_tree == current
        assert instance.node_tree == old and instance.inputs["Legacy"].default_value == 0.25


def test_growing_shader_group_preserves_slots(sources):
    ds = micn.open(sources[0])
    volume = ds.volume
    channel = next(iter(volume.bundle.values()))
    channel.visible = False
    add = volume.material.node_tree.nodes["Add Shaders"]
    slot = channel.shader_slot
    branch = add.inputs[slot].links[0].from_socket
    target = add.outputs[0].links[0].to_socket
    volume.shader_count = len(add.inputs) + 2
    volume.ensure_channel_capacity()
    assert add.node_tree == ms.AddShaders.create_group(volume.shader_count)
    assert add.inputs[slot].links[0].from_socket == branch
    assert add.outputs[0].links[0].to_socket == target
    assert channel.shader_slot == slot and not channel.visible


def test_default_volume_branch_and_slicing(sources):
    ds = micn.open(sources[0])
    tree = ds.volume.material.node_tree
    channel = next(iter(ds.volume.bundle.values()))
    combined = tree.nodes["Add Shaders"]
    shading = combined.inputs[channel.shader_slot].links[0].from_node
    assert shading.node_tree == ms.MicroscopyShading.create_group()
    alpha = shading.inputs["Alpha"].links[0].from_node
    assert alpha.node_tree == ms.VolumeAlpha.create_group()
    assert shading.inputs["Alpha-Intensity Coupling"].links[0].from_socket == alpha.outputs["Alpha-Intensity Coupling"]
    lut = shading.inputs["Color"].links[0].from_node
    contrast = lut.inputs["Fac"].links[0].from_node
    limits = alpha.inputs["Value"].links[0].from_node
    assert contrast != limits
    assert contrast.inputs["Fac"].links[0].from_socket == limits.inputs["Fac"].links[0].from_socket
    assert all(n.parent == shading.parent for n in (alpha, lut, contrast, limits))

    output = tree.nodes["Material Output"].inputs["Volume"]
    remove_slicing(tree)
    assert output.links[0].from_node == combined
    slicer = insert_slicing(tree, ds.slicecube.object)
    assert slicer.node_tree == ms.SliceCube.create_group()
    assert slicer.inputs["Shader"].links[0].from_node == combined
    assert slicer.inputs["Slicing Object"].links[0].from_node.object == ds.slicecube.object
    assert output.links[0].from_node == slicer
    assert insert_slicing(tree, ds.slicecube.object) == slicer
    remove_slicing(tree)
    assert output.links[0].from_node == combined
