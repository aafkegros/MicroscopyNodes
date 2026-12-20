"""Non-interactive histogram displays for microscopy shader trees."""
import bpy
import numpy as np
from nodebpy import TreeBuilder, shader as s


def set_histogram(node: bpy.types.ShaderNodeFloatCurve, histogram):
    """Update the curve in place so layout, user links and node identity survive."""
    values = np.asarray(histogram, dtype=float).ravel()
    if values.size > 150:
        values, _ = np.histogram(np.arange(values.size), bins=150, weights=values)
    peak = values.max(initial=0.)
    values = values / peak if peak > 0 else np.zeros(1)
    curve = node.mapping.curves[0]
    count = len(values)
    while len(curve.points) > 2 * count:
        curve.points.remove(curve.points[-2])
    for i, height in enumerate(values):
        for j, offset in enumerate((0., .9)):
            x = (i + offset) / count
            index = 2 * i + j
            if index < len(curve.points):
                point = curve.points[index]
                point.location = x, height
            else:
                point = curve.points.new(x, height)
            point.handle_type = "VECTOR"
    node.mapping.update()


def draw_histogram(tree: bpy.types.ShaderNodeTree, histogram, *, location=(0, 0), width=1000):
    """Add one display node without rearranging the surrounding graph."""
    with TreeBuilder.shader(tree, clear=False, arrange=None, split_inputs=False):
        node = s.FloatCurve().node
    node.location = location
    node.width = width
    node.label = "Histogram (non-interactive)"
    node.name = "[Histogram]"
    node.inputs["Factor"].hide = True
    node.inputs["Value"].hide = True
    node.outputs["Value"].hide = True
    set_histogram(node, histogram)
    return node


def update_histogram(tree: bpy.types.ShaderNodeTree, identifier: str, histogram):
    node = tree.nodes.get(f"[Histogram_{identifier}]")
    if node is not None and node.bl_idname == "ShaderNodeFloatCurve":
        set_histogram(node, histogram)
