"""Resolve individual imports directly from the live Blender trees."""
from collections.abc import Iterator, Mapping
from typing import TypeAlias, TypeGuard

import bpy
from nodebpy.builder import FloatSocketGrid

from .. import objects as _objects
from ..models.names import unique_channel_name
from ..nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume
from ..nodes.geometry.import_node import ImportGroup, MicroscopyVolumeNode


Import: TypeAlias = ImportMicroscopyVolume | ImportMicroscopyMeshes


def binding_id(node) -> str:
    """Applied data opening, shared by copies until one is rebound."""
    return node.get("_MiN_binding_id") or graph_key(node)


def graph_key(node) -> str:
    """Local helper suffix, also used to recover older imports without a binding UUID."""
    return node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))


def is_import_group(node) -> TypeGuard[ImportGroup]:
    """Accept built-in geometry groups and our custom class, never arbitrary Python nodes."""
    return isinstance(node, ImportGroup) and node.node_tree is not None


def is_managed_import(node) -> TypeGuard[ImportGroup]:
    """Resolve marked instances including pending imports and older name-only graphs."""
    return is_import_group(node) and ("_MiN_source_id" in node or node.name.startswith("IMPORT_ch_id"))


def is_stream_input(node, holder) -> TypeGuard[ImportGroup]:
    """Accept also unmarked copies whose file and channel can be matched by the reader."""
    if not is_import_group(node):
        return False
    if "Grid" in node.outputs:
        required = ("Vertex Offset", "Source", "Scale Mode")
    elif "Geometry" in node.outputs:
        required = ("resolution", "original_path", "channel_ix")
    else:
        return False
    if any(key not in node.inputs for key in (*required, "Include", "Holder")):
        return False
    owner = node.inputs["Holder"]
    return not owner.is_linked and owner.default_value == holder


def ram_imports(holder: bpy.types.Object) -> Iterator[ImportGroup]:
    """Inspect saved bindings without constructing databpy wrappers during UI draw."""
    from ..blender.modifiers import get_min_gn
    from ..nodes.geometry.utilities._import_access import is_ram
    from .multichannel import local_name

    for child in holder.children:
        if local_name(child) is None:
            continue
        for node in get_min_gn(child).node_group.nodes:
            if is_managed_import(node) and is_stream_input(node, holder) and is_ram(node):
                yield node


def _validate_import(node, *, mesh=False):
    """Check the live interface before adopting it, including renamed groups."""
    if not is_import_group(node):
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
    # Re-enabling the extension in an open file can leave Blender's inferred
    # structure DYNAMIC until it refreshes the group interface.
    if isinstance(node, MicroscopyVolumeNode) and node.outputs["Grid"].inferred_structure_type == "DYNAMIC":
        node.node_tree.interface_update(bpy.context)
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

    def _entries(self) -> dict[str, ImportGroup]:
        entries: dict[str, ImportGroup] = {}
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
