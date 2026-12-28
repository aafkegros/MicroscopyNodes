"""Channel controls backed by the Geometry Nodes modifier and its interface."""
from collections.abc import Mapping
from typing import Any

import bpy
from nodebpy.builder import Socket

from ..handle_blender_structs.node_handling import modifier_input

from .. import blender_objects as _objects


def is_animated(owner, prop):
    animation = owner.id_data.animation_data
    if not animation:
        return False
    from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot

    path = owner.path_from_id(prop)
    bag = animdata_get_channelbag_for_assigned_slot(animation)
    return bool(animation.drivers.find(path) or (bag and bag.fcurves.find(path)))


def _panel_key(socket_id):
    return "_MiN_panel_" + socket_id


def input_panel(channel):
    """Only the panel identifier lives on the bundle. Blender owns the controls."""
    identifier = channel._input.node.get(_panel_key(channel._socket_id))
    if identifier is None:
        return None
    tree = channel._representation.node_tree
    return next((item for item in tree.interface.items_tree
                 if item.item_type == "PANEL" and item.identifier == identifier), None)


def managed_input(tree, item):
    if getattr(item, "default_attribute_name", "").endswith("_SWITCH_]"):
        return True
    bundle = tree.nodes.get("Channel Bundle")
    return bundle is not None and item.parent.index != -1 and any(
        bundle.get(_panel_key(socket.identifier)) == item.parent.identifier
        for socket in bundle.inputs
    )


def sort_panels(obj):
    """Order managed panels by bundle position, retaining the other interface items."""
    if not obj.exists:
        return
    tree = obj.node_tree
    bundle = tree.nodes.get("Channel Bundle")
    if bundle is None:
        return
    interface = tree.interface
    by_id = {item.identifier: item for item in interface.items_tree
             if item.item_type == "PANEL" and item.parent.index == -1}
    panels = []
    for socket in bundle.inputs:
        panel = by_id.get(bundle.get(_panel_key(socket.identifier)))
        if panel is not None:
            if panel.name != socket.name:
                panel.name = socket.name
            panels.append(panel)
    # Swap only the managed positions, including when a user panel is between them.
    for panel, position in zip(panels, sorted(p.position for p in panels)):
        old_position = panel.position
        if old_position == position:
            continue
        displaced = next(p for p in panels if p.position == position)
        interface.move(panel, position)
        if displaced.position != old_position:
            # Blender inserts before the target in the pre-move list.
            interface.move(displaced, old_position + 1)


class ChannelInput:
    """Live modifier value. Resolve the Blender socket by identifier after each edit."""

    def __init__(self, channel: "_objects.channels._Channel", identifier: str):
        self._channel = channel
        self.identifier = identifier

    @property
    def socket(self) -> bpy.types.NodeTreeInterfaceSocket:
        """Live interface socket for this control. Raises `ReferenceError` if the control was removed."""
        for _, item in _sockets(self._channel):
            if item.identifier == self.identifier:
                return item
        raise ReferenceError("The channel input was removed")

    @property
    def modifier_input(self) -> Any:
        """Blender modifier property whose type depends on the interface socket."""
        return modifier_input(self._channel._representation.gn_mod, self.socket)

    @property
    def value(self) -> Any:
        """Current modifier value in the socket’s native type. Assignment tags the object for evaluation."""
        return self.modifier_input.value

    @value.setter
    def value(self, value):
        control = self.modifier_input
        control.value = value
        # The RAM reader reads evaluated modifier properties on the next refresh.
        control.id_data.update_tag()

    def keyframe_insert(self, *, frame: float) -> bool:
        """Keyframe the current modifier value at the given frame and return Blender’s success flag."""
        return self.modifier_input.keyframe_insert("value", frame=frame)


def _legacy_labels(key):
    return {f"[{key}_THRESHOLD_]": "Threshold", f"[{key}_SWITCH_]": "Include"}


def update_legacy_inputs(tree, key, name, *, surface):
    """Refresh old flat inputs without creating them in new graphs."""
    labels = _legacy_labels(key)
    obsolete = {f"[{key}_VOXEL_SIZE_{i}]" for i in range(4)} if surface else set()
    interface = tree.interface
    for item in reversed(list(interface.items_tree)):
        tag = getattr(item, "default_attribute_name", "")
        if tag in obsolete:
            interface.remove(item)
        elif tag in labels:
            item.name = name if labels[tag] == "Include" else f"{name} Threshold"


def _sockets(channel):
    panel = input_panel(channel)
    if panel is not None:
        for item in panel.interface_items:
            if item.item_type == "SOCKET" and item.in_out == "INPUT":
                yield item.name, item

    # Earlier default trees used tagged, flat modifier inputs. Leave them in place.
    node = channel._raw_import
    if node is None or node.get("_MiN_bundle_socket", channel._socket_id) != channel._socket_id:
        return
    from ..blender_state.sources import graph_key
    legacy = _legacy_labels(graph_key(node))
    for item in channel._representation.node_tree.interface.items_tree:
        name = legacy.get(getattr(item, "default_attribute_name", ""))
        if name and item.parent.index == -1:
            yield name, item


class ChannelInputs(Mapping[str, ChannelInput]):
    def __init__(self, channel):
        self._channel = channel

    def __getitem__(self, name):
        for label, item in _sockets(self._channel):
            if name == label:
                return ChannelInput(self._channel, item.identifier)
        raise KeyError(name)

    def __iter__(self):
        return (name for name, _ in _sockets(self._channel))

    def __len__(self):
        return sum(1 for _ in _sockets(self._channel))


_SOCKET_TYPES = {
    "VALUE": "NodeSocketFloat", "INT": "NodeSocketInt", "BOOLEAN": "NodeSocketBool",
    "VECTOR": "NodeSocketVector", "RGBA": "NodeSocketColor", "STRING": "NodeSocketString",
    "OBJECT": "NodeSocketObject", "MATERIAL": "NodeSocketMaterial", "IMAGE": "NodeSocketImage",
    "COLLECTION": "NodeSocketCollection", "ROTATION": "NodeSocketRotation",
}


def expose_input(channel, name, target, min_value, max_value):
    obj = channel._representation
    tree = obj.node_tree
    socket = target.socket if isinstance(target, Socket) else target
    if not isinstance(socket, bpy.types.NodeSocket) or socket.is_output or socket.id_data != tree:
        raise ValueError("Expected a node input in the channel’s geometry tree")
    if not name.strip():
        raise ValueError("A channel input needs a name")
    if (socket.type not in _SOCKET_TYPES or socket.is_multi_input
            or socket.display_shape in {"VOLUME_GRID", "LIST"} or not hasattr(socket, "default_value")):
        raise TypeError("Expected a single modifier value")
    if min_value is not None or max_value is not None:
        if socket.type not in {"VALUE", "INT", "VECTOR"}:
            raise TypeError("This input does not support limits")
        if min_value is not None and max_value is not None and min_value > max_value:
            raise ValueError("min_value must not exceed max_value")
    existing = channel.inputs.get(name)
    if existing is not None:
        if any(link.from_node.type == "GROUP_INPUT" and link.from_socket.identifier == existing.identifier
               for link in socket.links):
            return existing
        raise ValueError(f"Channel input {name!r} already exists")
    if socket.is_linked or is_animated(socket, "default_value"):
        raise ValueError("Cannot expose a linked, animated or driven input")

    interface = tree.interface
    panel = input_panel(channel)
    created = panel is None
    if created:
        panel = interface.new_panel(channel.name)
        channel._input.node[_panel_key(channel._socket_id)] = panel.identifier
    item = None
    try:
        item = interface.new_socket(name=name, in_out="INPUT", socket_type=_SOCKET_TYPES[socket.type], parent=panel)
        item.from_socket(socket.node, socket)
        item.name = name
        if min_value is not None:
            item.min_value = min_value
        if max_value is not None:
            item.max_value = max_value
        item.default_value = socket.default_value
        modifier_input(obj.gn_mod, item).value = item.default_value
        if socket.name == "Include":
            interface.move(item, 0)
        sort_panels(obj)
        group = next((n for n in tree.nodes if n.type == "GROUP_INPUT"), None)
        if group is None:
            group = tree.nodes.new("NodeGroupInput")
        source = next(out for out in group.outputs if out.identifier == item.identifier)
        tree.links.new(source, socket)
        return ChannelInput(channel, item.identifier)
    except Exception:
        if item is not None:
            interface.remove(item)
        if created:
            interface.remove(panel)
            del channel._input.node[_panel_key(channel._socket_id)]
        raise


def remove_input(channel, name):
    """Disconnect a single constant control without discarding animation or other links."""
    control = channel.inputs[name]
    item = control.socket
    owner = control.modifier_input
    if owner.type != "VALUE" or is_animated(owner, "value"):
        raise ValueError("Cannot remove a computed, animated or driven channel input")
    tree = channel._representation.node_tree
    targets = [link.to_socket for link in tree.links if link.from_node.type == "GROUP_INPUT"
               and link.from_socket.identifier == item.identifier]
    if len(targets) > 1:
        raise ValueError("Cannot remove an input shared by multiple links")
    if targets:
        target = targets[0]
        if is_animated(target, "default_value") or not hasattr(target, "default_value"):
            raise ValueError("Cannot restore this node input as a constant")
        target.default_value = owner.value
    panel = input_panel(channel)
    tree.interface.remove(item)
    if panel is not None and not panel.interface_items:
        tree.interface.remove(panel)
        del channel._input.node[_panel_key(channel._socket_id)]
