from nodebpy import TreeBuilder, shader as s
from nodebpy.builder import ShaderSocket


def channel_frame(tree, name, label, color):
    """Reuse the managed layout frame without moving any existing nodes."""
    frame = tree.nodes.get(name)
    if frame is None:
        frame = tree.nodes.new("NodeFrame")
        frame.name = name
        frame.label = label
        frame.label_size = 50
        frame.shrink = True
        frame.use_custom_color = True
        frame.color = color
    return frame


def expand_node_ui(node):
    if hasattr(node, "show_options"):
        node.show_options = True
    for socket in getattr(node, "inputs", []):
        if hasattr(socket, "show_expanded"):
            socket.show_expanded = True
    return node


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


SLICE_CUBE_SHADER_NODE = "[Microscopy Nodes Slice Cube]"
SLICE_CUBE_TEXCOORD_NODE = "[Microscopy Nodes Slice Cube Coordinates]"


def layout_slicing_nodes(slicecube, texcoord, source_node, output_node):
    common_parent = source_node.parent
    if output_node.parent != common_parent:
        common_parent = None
    slicecube.parent = common_parent
    texcoord.parent = common_parent

    previous_shift = float(slicecube.get("output_shift_x", 0.0))
    if previous_shift:
        output_node.location = (
            output_node.location[0] - previous_shift,
            output_node.location[1],
        )
        del slicecube["output_shift_x"]

    source_right = source_node.location[0] + source_node.width
    output_left = output_node.location[0]
    gap = output_left - source_right
    center_y = (source_node.location[1] + output_node.location[1]) / 2
    slicecube.location = (
        source_right + (gap - slicecube.width) / 2,
        center_y,
    )
    texcoord.location = (
        source_right + (gap - texcoord.width) / 2,
        center_y + 220,
    )


def slicing_node(target):
    if target.is_linked:
        node = target.links[0].from_node
        if node.name.startswith(SLICE_CUBE_SHADER_NODE):
            return node
    return None


def insert_slicing(group, slice_obj):
    output = group.get_output_node("ALL")
    if output is None:
        return None
    first = None
    for name in ("Surface", "Volume"):
        target = output.inputs[name]
        if target.is_linked:
            node = _slice_output(group, target, slice_obj)
            if first is None:
                first = node
    return first


def _slice_output(group, output_input, slice_obj):
    from ..nodes.shader import SliceCube

    links = group.links
    outnode = output_input.node
    existing = slicing_node(output_input)
    if existing is not None:
        coords = existing.inputs["Slicing Object"]
        shader = existing.inputs["Shader"]
        if coords.is_linked and shader.is_linked:
            texcoord = coords.links[0].from_node
            if texcoord.name.startswith(SLICE_CUBE_TEXCOORD_NODE):
                texcoord.object = slice_obj
                layout_slicing_nodes(existing, texcoord, shader.links[0].from_node, outnode)
        return existing

    source_socket = output_input.links[0].from_socket
    lastnode = source_socket.node

    with TreeBuilder.shader(group, arrange=None, split_inputs=False):
        coords = s.TextureCoordinate(object=slice_obj).props(label="Slice Cube Coordinates", width=200)
        texcoord = coords.node
        texcoord.name = SLICE_CUBE_TEXCOORD_NODE
        for output in texcoord.outputs:
            output.hide = output.name != "Object"
        slicecube = SliceCube(
            shader=ShaderSocket(source_socket), slicing_object=coords.o.object,
        ).props(label="Slice Cube", width=250).node
        slicecube.name = SLICE_CUBE_SHADER_NODE

    slicecube.inputs[0].show_expanded = True
    if lastnode.inputs:
        lastnode.inputs[0].show_expanded = True

    links.remove(output_input.links[0])
    links.new(slicecube.outputs.get("Shader"), output_input)
    layout_slicing_nodes(slicecube, texcoord, lastnode, outnode)
    return slicecube


def remove_slicing(group):
    for node in [n for n in group.nodes if n.name.startswith(SLICE_CUBE_SHADER_NODE)]:
        _remove_slicer(group, node)


def _remove_slicer(group, slicecube):
    nodes = group.nodes
    links = group.links
    coords = slicecube.inputs["Slicing Object"]
    texcoord = coords.links[0].from_node if coords.is_linked else None
    shader_input = slicecube.inputs.get("Shader")
    shader_output = slicecube.outputs.get("Shader")
    source_socket = shader_input.links[0].from_socket if shader_input.links else None
    target_sockets = [link.to_socket for link in shader_output.links]
    output_shift_x = float(slicecube.get("output_shift_x", 0.0))
    if source_socket is not None:
        for target_socket in target_sockets:
            links.new(source_socket, target_socket)
            target_node = target_socket.node
            target_node.location = (
                target_node.location[0] - output_shift_x,
                target_node.location[1],
            )

    nodes.remove(slicecube)
    if texcoord is not None and texcoord.name.startswith(SLICE_CUBE_TEXCOORD_NODE) and not any(o.is_linked for o in texcoord.outputs):
        nodes.remove(texcoord)
