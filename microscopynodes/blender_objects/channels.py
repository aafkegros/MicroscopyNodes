"""Live views of Blender bundle inputs. No source model is required."""
from collections.abc import Mapping

import bpy
from nodebpy.builder import FloatSocketGrid, GeometrySocket, Socket

from ..handle_blender_structs.node_handling import get_min_gn, modifier_input
from .channel_inputs import (
    ChannelInput, ChannelInputs, expose_input, input_panel, is_animated, managed_input, remove_input,
)
from .styles import MeshBranch, VolumeBranch

from .. import blender_objects as _objects
from ..blender_state.sources import _wrap_volume, is_managed_import, wrap_import
from ..nodes.shader.builders import combiner
from ..nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes


def find_import_node(tree, source_id: str) -> bpy.types.Node | None:
    """Resolve managed nodes after renames, including older name-only graphs."""
    node = tree.nodes.get("IMPORT_" + source_id)
    if node is not None and is_managed_import(node) and node.get("_MiN_source_id", source_id) == source_id:
        return node
    return next((n for n in tree.nodes if n.get("_MiN_source_id") == source_id and is_managed_import(n)), None)


def associated_input(bundle, node):
    """Resolve an explicit import-to-bundle association, including older name-based files."""
    if bundle is None:
        return None
    key = node.get("_MiN_bundle_socket")
    if key is not None:
        return next((socket for socket in bundle.inputs if socket.identifier == key), None)
    if node.name.startswith("IMPORT_ch_id"):
        name = bundle.get("channel_" + node.name.removeprefix("IMPORT_"))
        if name:
            return bundle.inputs.get(name)
    return None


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
        if prop == "value":
            owner.id_data.update_tag()


class _Channel:
    """One bundle socket. A lazy object selector can outlive this particular channel."""

    def __init__(self, representation: "_objects.multichannel.MultiChannelObject", socket: bpy.types.NodeSocket):
        self._owner = representation
        self._key = representation.local_name
        self._object_id = representation.object.session_uid
        self._tree_id = socket.id_data.session_uid
        self._bundle_id = socket.node.as_pointer()
        self._socket_id = socket.identifier

    @property
    def _input(self) -> bpy.types.NodeSocket:
        # Socket identifiers are local to the bundle and can repeat in another graph.
        obj = self._owner.dataset._objects_by_name().get(self._key)
        if obj is None or obj.session_uid != self._object_id:
            raise ReferenceError(f"The original {self._key!r} object was removed, renamed or replaced")
        tree = get_min_gn(obj).node_group
        bundle = tree.nodes.get("Channel Bundle")
        if tree.session_uid != self._tree_id or bundle is None or bundle.as_pointer() != self._bundle_id:
            raise ReferenceError(f"The channel bundle on {self._key!r} was removed or replaced")
        for socket in bundle.inputs:
            if socket.identifier == self._socket_id:
                if socket.type != ("VALUE" if isinstance(self, VolumeChannel) else "GEOMETRY"):
                    raise ReferenceError("The bundle entry changed type")
                return socket
        raise ReferenceError("The bundle entry was removed")

    @property
    def _representation(self):
        # Also validate operations on retained input and shader handles.
        self._input
        return self._owner

    @property
    def name(self) -> str:
        return self._input.name

    @property
    def identifier(self) -> str:
        """Object UUID and bundle socket ID. Reacquire the channel after replacing its graph."""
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
        socket = self._input
        bundle = socket.node
        for node in self._owner._import_nodes():
            if associated_input(bundle, node) == socket:
                return node
        # Without an association, follow direct links, reroutes and the recipe mesher.
        seen = set()
        while socket.is_linked:
            node = socket.links[0].from_node
            if node in seen:
                break
            seen.add(node)
            if node.type == "REROUTE":
                socket = node.inputs[0]
            elif node.bl_idname == "GeometryNodeGridToMesh" and node.name.startswith("GRID_TO_MESH_"):
                socket = node.inputs["Grid"]
            else:
                return node if node in self._owner._import_nodes() else None
        return None

    @property
    def _branch(self):
        # Resolve the current link rather than caching a slot or material.
        target = self._input
        materials = self._owner.object.data.materials
        if not materials or not materials[0] or not materials[0].node_tree:
            return None
        add = combiner(materials[0].node_tree, volume=isinstance(self, VolumeChannel))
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
                combine = target.node
                suffix = frame.name.removeprefix("[frame_").removesuffix("]")
                if combine.get("channel_" + suffix) == target.name:
                    return index, link, frame
        return None

    @property
    def shader_slot(self) -> int | None:
        """Current combiner input index, or None without a managed shader link."""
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
        control = inclusion_control(self._owner.gn_mod, node)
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
        return wrap_import(node) if node is not None else None

    @property
    def shader(self) -> MeshBranch:
        return MeshBranch(self)

    @property
    def mesh(self) -> GeometrySocket:
        return GeometrySocket(self._upstream)
