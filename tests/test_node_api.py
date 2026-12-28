"""Public microscopy groups share Blender definitions and native nodebpy accessors."""
from types import SimpleNamespace
from typing import Literal, get_args, get_origin, get_type_hints

import bpy
import pytest
from nodebpy import TreeBuilder
from nodebpy.builder import (
    CustomGeometryGroup, CustomShaderGroup, FloatSocketGrid, GeometrySocket, ShaderSocket, SocketAccessor,
)

import microscopynodes as micn
from microscopynodes.handle_blender_structs.node_handling import insert_slicing, remove_slicing
from microscopynodes.nodes import SHADER_GROUPS, node_group
from microscopynodes.nodes import geometry as mg, shader as ms
from microscopynodes.nodes.geometry.import_node import MicroscopyVolumeNode
from microscopynodes.ui import node_menus
from microscopynodes.ui.node_menus import geometry as menus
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
            assert group.__module__.startswith(namespace.__name__ + ".")
            if not isinstance(group, type) or not issubclass(group, base):
                continue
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
                    if value.socket.type == "MENU" and hints is group._Inputs:
                        annotation = group.__init__.__annotations__[attr]
                        choices = [choice for arg in get_args(annotation)
                                   if get_origin(arg) is Literal for choice in get_args(arg)]
                        assert choices and str not in get_args(annotation), (name, attr)
                        original = value.socket.default_value
                        for choice in choices:
                            value.socket.default_value = choice
                            assert value.socket.default_value == choice
                        value.socket.default_value = original


def test_math_operations_match_blender():
    choices = set(bpy.types.ShaderNodeMath.bl_rna.properties["operation"].enum_items.keys())
    for method in (ms.ElementWiseCompare.__init__, ms.ElementWiseCompare.create_group):
        assert set(get_args(method.__annotations__["operation"])) == choices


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


def test_custom_import_instances(sources):
    ds = micn.Dataset()
    with ds.multichannel("Cells") as cells:
        raw = cells.import_grid(sources[0], name="DNA")
        signal = cells.add_channel("Signal", grid=raw.o.grid)
    node = raw.node
    assert isinstance(node, MicroscopyVolumeNode)
    assert cells.sources["DNA"].node == signal.import_node.node == node
    assert isinstance(signal.import_node.o.grid, FloatSocketGrid)
    assert node.node_tree == mg.ImportMicroscopyVolume.create_group()

    def has_volume():
        bpy.context.view_layer.update()
        evaluated = cells.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return evaluated.evaluated_geometry().volume is not None

    assert has_volume()
    node.inputs["Include"].default_value = False
    assert not has_volume()
    node.inputs["Include"].default_value = True
    assert has_volume()

    copied = cells.node_tree.copy()
    duplicate = copied.nodes[node.name]
    assert isinstance(duplicate, MicroscopyVolumeNode)
    assert duplicate.node_tree == node.node_tree
    duplicate.inputs["Normalized"].default_value = False
    assert node.inputs["Normalized"].default_value
    bpy.data.node_groups.remove(copied)


def test_reregister_custom_import(sources):
    ds = micn.Dataset(sources[0], cache_option="PATH", cache_path=sources[0].parent)
    obj = ds.volume
    name, = obj.sources
    original = obj.sources[name].node
    definition = original.node_tree
    name_in_tree = original.name
    bpy.utils.unregister_class(MicroscopyVolumeNode)
    bpy.utils.register_class(MicroscopyVolumeNode)
    restored = obj.sources[name]
    assert isinstance(restored.o.grid, FloatSocketGrid)
    assert restored.node == obj.node_tree.nodes[name_in_tree]
    assert restored.node.node_tree == definition
    assert restored.o.grid.socket.is_linked


def test_builtin_and_custom_imports_share_definition(sources):
    ds = micn.Dataset(sources[0])
    obj = ds.volume
    custom, = obj.sources.values()
    tree = obj.node_tree
    legacy = tree.nodes.new("GeometryNodeGroup")
    legacy.node_tree = custom.node.node_tree
    legacy.name = "IMPORT_ch_id42"
    legacy.label = "Saved"
    legacy.inputs["Holder"].default_value = ds.holder.object
    legacy.inputs["original_path"].default_value = str(sources[0])
    assert obj.sources["Saved"].node == legacy
    assert obj.sources["Saved"].path == str(sources[0])
    unrelated = tree.nodes.new("GeometryNodeGroup")
    unrelated.node_tree = bpy.data.node_groups.new("User grid", "GeometryNodeTree")
    unrelated.node_tree.interface.new_socket(name="Grid", in_out="OUTPUT", socket_type="NodeSocketFloat")
    assert len(obj.sources) == 2


def test_reuse_renamed_import(sources):
    ds = micn.Dataset(sources[0])
    source = next(iter(ds.volume.sources.values()))
    entry = ds.volume.channels[source.node.label]
    raw = entry.import_node.node
    entry.remove_input("Include")  # Exercise a manually animated node socket.
    raw.name = "My renamed input"
    raw.node_tree.name = "Custom import definition"
    raw.inputs["Include"].default_value = False
    raw.inputs["Include"].keyframe_insert("default_value", frame=0)
    tree = ds.volume.node_tree
    original = (len(tree.nodes), len(bpy.data.node_groups), len(tree.links))
    calibration = source.affine
    for handle in (ds, micn.Dataset.from_holder(ds.holder.object)):
        with handle.volume() as volume:
            wrapped = volume.sources[raw.label]
            assert type(wrapped) is mg.ImportMicroscopyVolume
            assert wrapped.node == raw
            assert wrapped.node_tree == raw.node_tree
            assert not wrapped.i.channel_affine_matrix.socket.is_linked
            assert (wrapped.affine == calibration).all()
            assert not wrapped.i.include.socket.default_value
            assert isinstance(wrapped.o.grid, FloatSocketGrid)
            assert isinstance(wrapped.o.volume, GeometrySocket)
            assert wrapped.o.grid.socket == wrapped.o["Grid"].socket
        assert (len(tree.nodes), len(bpy.data.node_groups), len(tree.links)) == original
    assert raw.inputs["Include"].keyframe_delete("default_value", frame=0)


def test_reject_incompatible_import(sources):
    ds = micn.Dataset(sources[0])
    source = next(iter(ds.volume.sources.values()))
    raw = ds.volume.channels[source.node.label].import_node.node
    raw.node_tree = mg.MaskGrid.create_group()
    with pytest.raises(ValueError, match="Include"):
        with ds.volume() as volume:
            volume.sources[raw.label]
    assert raw.node_tree == mg.MaskGrid.create_group()


def test_node_menu_registration():
    assert MicroscopyVolumeNode.is_registered
    for cls in node_menus.CLASSES:
        assert cls.is_registered, cls.__name__
        assert micn.all_classes.count(cls) == 1
    for name in ("add_geometry_node_group", "add_empty_channel", "add_lut",
                 "replace_lut", "reverse_lut", "add_pixel_intensities_lut"):
        assert getattr(bpy.ops.microscopynodes, name).get_rna_type()

    rows = []
    menu = SimpleNamespace(layout=SimpleNamespace(
        menu=lambda identifier, **kwargs: rows.append(identifier),
        operator=lambda identifier, **kwargs: rows.append(identifier) or SimpleNamespace(),
    ))
    menus.MIN_MT_GEOMETRY_NODES_ADD.draw(menu, None)
    assert rows == [
        "MIN_MT_COMBINE_CHANNELS_ADD", "MIN_MT_MASKING_ADD", "MIN_MT_ANNOTATION_ADD",
        "MIN_MT_CMAP_ADD", "MIN_MT_MEASURE_ADD", "MIN_MT_PROCESS_ADD", "MIN_MT_UTILITIES_ADD",
    ]
    rows.clear()
    node_menus.shader.MIN_MT_SHADER_NODES_ADD.draw(menu, None)
    assert rows == ["microscopynodes.add_empty_channel"] * 2 + ["MIN_MT_CMAP_ADD"]


def test_geometry_menu_and_lookup():
    # Capture the menu operators without needing a visible Blender node editor.
    rows = []

    def operator(identifier, *, text):
        row = SimpleNamespace(identifier=identifier, text=text)
        rows.append(row)
        return row

    menu = SimpleNamespace(layout=SimpleNamespace(operator=operator))
    for category in menus.CATEGORIES:
        menu.groups = category.groups
        rows.clear()
        category.draw(menu, None)
        groups = [row for row in rows if row.identifier == "microscopynodes.add_geometry_node_group"]
        assert [row.text for row in groups] == [group._name for group in category.groups]
        for row, group in zip(groups, category.groups):
            assert row.node_name == row.text
            assert node_group(row.node_name) == group.create_group()
    assert [g._name for g in menus.MIN_MT_ANNOTATION_ADD.groups] == [
        "Scale Grid", "Scale Bar (dynamic)", "Scale Bar (Rigid)", "Time Annotation",
        "Align Text To Active Camera",
    ]
    assert mg.MicroscopyGridToPoints not in menus.MIN_MT_UTILITIES_ADD.groups
    for group in (mg.GridVerts, mg.ScaleBox, mg.Crosshatch, mg.HolderBundleInputs, mg.MicroscopyGridToPoints):
        assert node_group(group._name) == group.create_group()
    for name, group in SHADER_GROUPS.items():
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
    ds = micn.Dataset(sources[0])
    volume = ds.volume
    channel = next(iter(volume.channels.values()))
    channel.visible = False
    add = volume.material.node_tree.nodes["Add Shaders"]
    slot = channel.shader_slot
    branch = add.inputs[slot].links[0].from_socket
    target = add.outputs[0].links[0].to_socket
    count = len(add.inputs) + 2
    opacity = channel.shader.volume_alpha.inputs["Alpha Multiplier"]
    channel.shader.opacity = .25
    opacity.keyframe_insert("default_value", frame=1)
    channel.shader.opacity = .75
    opacity.keyframe_insert("default_value", frame=2)
    with volume() as obj:
        for i in range(2):
            obj.add_channel(f"Copy {i}", grid=channel.grid)
    bpy.context.scene.frame_set(1)
    assert channel.shader.opacity == pytest.approx(.25)
    bpy.context.scene.frame_set(2)
    assert channel.shader.opacity == pytest.approx(.75)
    assert len(add.inputs) == count
    assert add.node_tree == ms.AddShaders.create_group(count)
    assert add.inputs[slot].links[0].from_socket == branch
    assert add.outputs[0].links[0].to_socket == target
    assert channel.shader_slot == slot and not channel.visible


def test_default_volume_branch_and_slicing(sources):
    ds = micn.Dataset(sources[0])
    tree = ds.volume.material.node_tree
    channel = next(iter(ds.volume.channels.values()))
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
    output.node.name = "Custom output"
    assert insert_slicing(tree, ds.slicecube.object) is not None
    remove_slicing(tree)
    tree.links.remove(output.links[0])
    assert insert_slicing(tree, ds.slicecube.object) is None
    assert not output.is_linked
