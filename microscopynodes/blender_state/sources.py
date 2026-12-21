"""Resolve individual imports directly from the live Blender trees."""
from collections.abc import Iterator, Mapping
from typing import TypeAlias

import bpy
from nodebpy.builder import FloatSocketGrid

from .. import blender_objects as _objects
from ..data_model import unique_channel_name
from ..nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume


Import: TypeAlias = ImportMicroscopyVolume | ImportMicroscopyMeshes


def source_id(node):
    return node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))


def _validate_import(node, *, mesh=False):
    """Check the live interface before adopting it, including renamed groups."""
    if not isinstance(node, bpy.types.GeometryNodeGroup) or node.node_tree is None:
        raise TypeError(f"{node.name!r} is not a geometry group instance")
    inputs = {"Holder": "OBJECT", "Include": "BOOLEAN", "original_path": "STRING", "channel_ix": "INT"}
    if mesh:
        inputs["resolution"] = "INT"
    else:
        inputs["Normalized"] = "BOOLEAN"
    outputs = {"Geometry": "GEOMETRY"} if mesh else {"Volume": "GEOMETRY", "Grid": "VALUE"}
    for sockets, required in ((node.inputs, inputs), (node.outputs, outputs)):
        for name, kind in required.items():
            socket = sockets.get(name)
            if socket is None or socket.type != kind:
                raise ValueError(f"{node.name!r} needs a {kind} socket named {name!r}")


def _wrap_volume(node: bpy.types.Node) -> ImportMicroscopyVolume:
    _validate_import(node)
    # Adopt without invoking the constructor, which would add a new instance.
    wrapped = ImportMicroscopyVolume._from_node(node)
    if not isinstance(wrapped.o.grid, FloatSocketGrid):
        raise ValueError(f"{node.name!r} must output a float grid")
    return wrapped


def wrap_import(node: bpy.types.Node) -> Import:
    """Adopt an existing group without inserting nodes or persisting a wrapper."""
    if "Grid" in node.outputs:
        return _wrap_volume(node)
    _validate_import(node, mesh=True)
    return ImportMicroscopyMeshes._from_node(node)


class Sources(Mapping[str, Import]):
    """All managed import instances in one object, keyed by their current labels."""

    def __init__(self, obj: "_objects.multichannel.MultiChannelObject"):
        self._obj = obj

    def _entries(self) -> dict[str, bpy.types.GeometryNodeGroup]:
        entries: dict[str, bpy.types.GeometryNodeGroup] = {}
        if self._obj.exists:
            for node in self._obj._import_nodes():
                # Keep every instance addressable without changing Blender labels.
                entries[unique_channel_name(node.label or node.name, entries.keys())] = node
        return entries

    def __getitem__(self, name: str) -> Import:
        return wrap_import(self._entries()[name])

    def __iter__(self) -> Iterator[str]:
        return iter(self._entries())

    def __len__(self) -> int:
        return len(self._entries())
