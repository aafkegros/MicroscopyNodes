"""Live views of Blender bundle inputs. No source model is required."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

import bpy
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from ..handle_blender_structs.node_handling import get_modifier_input_socket

if TYPE_CHECKING:
    from ..data_model import ChannelModel
    from .base import ChannelObject


def find_import_node(tree, source_id: str) -> bpy.types.Node | None:
    """Resolve managed nodes after renames, including older name-only graphs."""
    node = tree.nodes.get("IMPORT_" + source_id)
    if node is not None and node.get("_MiN_source_id", source_id) == source_id:
        return node
    return next((n for n in tree.nodes if n.get("_MiN_source_id") == source_id), None)


@dataclass(frozen=True)
class MissingRepresentation:
    """Reading an absent representation must never create Blender resources."""
    kind: str
    exists = False
    bundle = MappingProxyType({})

    @property
    def object(self):
        raise RuntimeError(f"This dataset has no {self.kind} representation")

    node_tree = material = bundle_socket = object


@dataclass(frozen=True)
class _Channel:
    _representation: "ChannelObject"
    _socket_id: str

    @property
    def _input(self):
        bundle = self._representation.node_tree.nodes["Channel Bundle"]
        for socket in bundle.inputs:
            if socket.identifier == self._socket_id:
                return socket
        raise ReferenceError("The bundle entry was removed")

    @property
    def name(self) -> str:
        return self._input.name

    @property
    def identifier(self) -> str:
        return f"{self._representation.min_type.name.lower()}:{self._socket_id}"

    @property
    def import_node(self) -> bpy.types.Node | None:
        """Managed source node, if this output has one."""
        tree = self._representation.node_tree
        bundle = tree.nodes["Channel Bundle"]
        for node in tree.nodes:
            if node.get("_MiN_bundle_socket") == self._socket_id:
                return node
            # Earlier files recorded a socket name on the bundle.
            if node.name.startswith("IMPORT_ch_id") and "_MiN_bundle_socket" not in node:
                if bundle.get("channel_" + node.name.removeprefix("IMPORT_")) == self.name:
                    return node
        return None

    @property
    def source_id(self) -> str | None:
        node = self.import_node
        if node is None:
            return None
        return node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))

    @property
    def source(self) -> "ChannelModel | None":
        """Optional import configuration supplied when loading this dataset."""
        key = self.source_id
        dataset = self._representation.dataset
        if dataset is None or key is None:
            return None
        return next((ch for ch in dataset.channels.values()
                     if ch.identifier == key), None)

    @property
    def shader_slot(self) -> int | None:
        key = self.source_id
        return self._representation.shader_slot(key) if key else None

    @property
    def visible(self) -> bool:
        node = self.import_node
        if node is None or "Include" not in node.inputs:
            return True
        include = node.inputs["Include"]
        if not include.is_linked:
            return bool(include.default_value)
        socket = include.links[0].from_socket
        if socket.node.type != "GROUP_INPUT":
            raise ValueError("Visibility is controlled by a custom node link")
        obj = self._representation
        interface = next(s for s in obj.node_tree.interface.items_tree
                         if getattr(s, "identifier", None) == socket.identifier)
        return bool(get_modifier_input_socket(obj.gn_mod, interface))

    @property
    def _upstream(self):
        socket = self._input
        if not socket.is_linked:
            raise RuntimeError(f"Bundle entry {socket.name!r} is disconnected")
        return socket.links[0].from_socket


class VolumeChannel(_Channel):
    @property
    def grid(self) -> FloatSocketGrid:
        return FloatSocketGrid(self._upstream)


class MeshChannel(_Channel):
    @property
    def mesh(self) -> GeometrySocket:
        return GeometrySocket(self._upstream)
