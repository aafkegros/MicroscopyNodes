"""Live views of Blender bundle inputs. No source model is required."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

import bpy
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from ..handle_blender_structs.node_handling import modifier_input

if TYPE_CHECKING:
    from ..data_model import ChannelModel
    from .base import ChannelObject


def find_import_node(tree, source_id: str) -> bpy.types.Node | None:
    """Resolve managed nodes after renames, including older name-only graphs."""
    node = tree.nodes.get("IMPORT_" + source_id)
    if node is not None and node.get("_MiN_source_id", source_id) == source_id:
        return node
    return next((n for n in tree.nodes if n.get("_MiN_source_id") == source_id), None)


def inclusion_control(modifier, node):
    """Return the editable control or None for a computed field."""
    socket = node.inputs["Include"]
    if not socket.is_linked:
        return socket, "default_value"
    source = socket.links[0].from_socket
    if source.node.type == "GROUP_INPUT":
        interface = next((item for item in modifier.node_group.interface.items_tree
                          if item.identifier == source.identifier), None)
        if interface and getattr(interface, "default_attribute_name", "").endswith("_SWITCH_]"):
            return modifier_input(modifier, interface), "value"
    return None


def set_included(obj, node, value):
    """GUI updates leave arbitrary links, drivers and animated inputs alone."""
    control = inclusion_control(obj.gn_mod, node)
    if control is None:
        return
    owner, prop = control
    animation = owner.id_data.animation_data
    if animation:
        from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot

        path = owner.path_from_id(prop)
        bag = animdata_get_channelbag_for_assigned_slot(animation)
        if animation.drivers.find(path) or (bag and bag.fcurves.find(path)):
            return
    setattr(owner, prop, value)


class Editable:
    def edit(self):
        from .editing import edit_representation

        return edit_representation(self.dataset, self.min_type)

    __call__ = edit


@dataclass(frozen=True)
class MissingRepresentation(Editable):
    """Reading an absent representation must never create Blender resources."""
    dataset: object
    min_type: object
    @property
    def exists(self):
        return self.dataset._child(self.min_type) is not None

    @property
    def bundle(self):
        return self.dataset._representation(self.min_type).bundle if self.exists else MappingProxyType({})

    def __getattr__(self, name):
        if name not in ("object", "node_tree", "material", "bundle_socket"):
            raise AttributeError(name)
        if not self.exists:
            raise RuntimeError(f"This dataset has no {self.min_type.name.lower()} representation")
        return getattr(self.dataset._representation(self.min_type), name)


@dataclass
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
        branch = self._branch
        if branch and (key := branch[2].get("_MiN_import_id")):
            return find_import_node(tree, key)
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
    def _branch(self):
        # Resolve the current link rather than caching a slot or material.
        self._input
        materials = self._representation.object.data.materials
        if not materials or not materials[0] or not materials[0].node_tree:
            return None
        add = materials[0].node_tree.nodes.get("Add Shaders")
        if add is None:
            return None
        for index, socket in enumerate(add.inputs):
            if not socket.is_linked:
                continue
            link = socket.links[0]
            frame = link.from_node.parent
            if frame is None:
                continue
            key = frame.get("_MiN_bundle_socket")
            if key == self._socket_id:
                return index, link, frame
            if key is None:
                # Legacy frames used the same channel suffix as the bundle mapping.
                combine = self._input.node
                suffix = frame.name.removeprefix("[frame_").removesuffix("]")
                if combine.get("channel_" + suffix) == self.name:
                    return index, link, frame
        return None

    @property
    def shader_slot(self) -> int | None:
        branch = self._branch
        return branch[0] if branch else None

    @property
    def visible(self) -> bool:
        branch = self._branch
        return not branch or not branch[1].is_muted

    @visible.setter
    def visible(self, value: bool):
        branch = self._branch
        if not branch:
            raise ValueError("This output has no managed shader connection")
        undo = getattr(self._representation, "_edit_undo", None)
        if undo is not None:
            undo.callback(setattr, branch[1], "is_muted", branch[1].is_muted)
        branch[1].is_muted = not value

    @property
    def included(self) -> bool | None:
        """Source inclusion, unknown for derived outputs and computed links."""
        node = self.import_node
        if node is None:
            return None
        control = inclusion_control(self._representation.gn_mod, node)
        return bool(getattr(*control)) if control else None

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
