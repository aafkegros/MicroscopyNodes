"""Geometry Nodes modifier and interface access."""


def get_min_gn(obj):
    for mod in obj.modifiers:
        if 'Microscopy Nodes' in mod.name:
            return mod
    return None


def get_interface_input(node_group, name):
    for item in node_group.interface.items_tree:
        if getattr(item, "item_type", None) == 'SOCKET' and item.in_out == 'INPUT' and item.name == name:
            return item
    raise KeyError(f"Input socket '{name}' not found")


def modifier_input(modifier, socket):
    return getattr(modifier.properties.inputs, socket.identifier)


def get_modifier_input_socket(modifier, socket):
    return modifier_input(modifier, socket).value


def set_modifier_input(modifier, name, value):
    item = get_interface_input(modifier.node_group, name)
    modifier_input(modifier, item).value = value
