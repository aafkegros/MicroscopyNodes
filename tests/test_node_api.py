"""Public microscopy groups share Blender definitions and native nodebpy accessors."""
from typing import get_type_hints

import bpy
import pytest
from nodebpy import TreeBuilder
from nodebpy.builder import CustomGeometryGroup, FloatSocketGrid, GeometrySocket, SocketAccessor

import microscopynodes as micn
from microscopynodes.nodes import geometry as mg, shader
from .test_dataset_state import sources


def test_native_socket_interfaces():
    assert micn.nodes.geometry is mg and micn.nodes.shader is shader
    with TreeBuilder.geometry("Microscopy socket interfaces", arrange=None):
        for name in mg.__all__:
            group = getattr(mg, name)
            assert issubclass(group, CustomGeometryGroup)
            node = group(None, 0, (1, 1, 1), "data") if group is mg.PackedVolume else group()
            for accessor, hints, sockets in (
                (node.i, group._Inputs, node.node.inputs),
                (node.o, group._Outputs, node.node.outputs),
            ):
                assert isinstance(accessor, SocketAccessor)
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
