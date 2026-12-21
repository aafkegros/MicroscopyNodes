"""Live views of Blender bundle inputs. No source model is required."""
from collections.abc import Mapping
from dataclasses import dataclass

import bpy
from nodebpy.builder import FloatSocketGrid, GeometrySocket, Socket

from ..handle_blender_structs.node_handling import modifier_input
from .channel_inputs import (
    ChannelInput, ChannelInputs, expose_input, input_panel, is_animated, managed_input, remove_input,
)
from .styles import MeshBranch, VolumeBranch

from .. import blender_objects as _objects
from ..blender_state.sources import ImportedSource
from ..nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes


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
        if interface and interface.socket_type == "NodeSocketBool" and managed_input(modifier.node_group, interface):
            control = modifier_input(modifier, interface)
            if control.type == "VALUE":
                return control, "value"
    return None


def set_included(obj, node, value):
    """GUI updates leave arbitrary links, drivers and animated inputs alone."""
    control = inclusion_control(obj.gn_mod, node)
    if control is None:
        return
    owner, prop = control
    if not is_animated(owner, prop):
        setattr(owner, prop, value)


@dataclass
class _Channel:
    _representation: "_objects.multichannel.MultiChannelObject"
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
        return f"{self._representation.uuid}:{self._socket_id}"

    @property
    def inputs(self) -> Mapping[str, ChannelInput]:
        """Modifier controls in this channel’s panel, read directly from Blender."""
        return ChannelInputs(self)

    @property
    def input_panel(self) -> bpy.types.NodeTreeInterfacePanel | None:
        return input_panel(self)

    def expose_input(self, name: str, socket: Socket | bpy.types.NodeSocket, *,
                     min_value: float | None = None, max_value: float | None = None) -> ChannelInput:
        """Expose a free node input, retaining its current value and any existing control."""
        return expose_input(self, name, socket, min_value, max_value)

    def remove_input(self, name: str) -> None:
        """Return a single unanimated modifier control to a constant node value."""
        remove_input(self, name)

    @property
    def _raw_import(self) -> bpy.types.Node | None:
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
        # Scripted outputs have no stored source association. Follow only
        # direct links and reroutes, never guess through a processing node.
        socket = self._input
        seen = set()
        while socket.is_linked:
            node = socket.links[0].from_node
            if node.type != "REROUTE":
                return node if node in self._representation.import_nodes else None
            if node in seen:
                break
            seen.add(node)
            socket = node.inputs[0]
        return None

    @property
    def source_id(self) -> str | None:
        node = self._raw_import
        if node is None:
            return None
        return node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))

    @property
    def source(self) -> "ImportedSource | None":
        """Live source binding, if this output has one."""
        key = self.source_id
        dataset = self._representation.dataset
        if dataset is None or key is None:
            return None
        return dataset.sources.by_id(key)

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
        branch[1].is_muted = not value

    @property
    def included(self) -> bool | None:
        """Source inclusion, unknown for derived outputs and computed links."""
        node = self._raw_import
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
    """One volume bundle entry and its live shader branch."""

    @property
    def import_node(self) -> ImportMicroscopyVolume | None:
        """Typed import for this grid, or None for a derived output. Use .node for bpy."""
        node = self._raw_import
        return _wrap_volume(node) if node is not None else None

    @property
    def shader(self) -> VolumeBranch:
        return VolumeBranch(self)

    @property
    def grid(self) -> FloatSocketGrid:
        return FloatSocketGrid(self._upstream)


class MeshChannel(_Channel):
    """One mesh bundle entry, built from a grid, imported labels or custom geometry."""

    @property
    def import_node(self) -> ImportMicroscopyVolume | ImportMicroscopyMeshes | None:
        """Typed grid or label import, or None when no single import is associated."""
        node = self._raw_import
        if node is None:
            return None
        if "Grid" in node.outputs:
            return _wrap_volume(node)
        _validate_import(node, mesh=True)
        return ImportMicroscopyMeshes._from_node(node)

    @property
    def shader(self) -> MeshBranch:
        return MeshBranch(self)

    @property
    def mesh(self) -> GeometrySocket:
        return GeometrySocket(self._upstream)
