"""Node frame layout and socket display."""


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
