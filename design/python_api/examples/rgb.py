"""Combine three linear intensity grids in one live shader branch."""
from nodebpy import TreeBuilder, shader as s

from intensity import unit_display_range


def mix_rgb(red, green, blue):
    red = s.CombineColor.rgb(red=red).o.color
    green = s.CombineColor.rgb(green=green).o.color
    blue = s.CombineColor.rgb(blue=blue).o.color
    rg = s.Mix.color(factor=1.0, a=red, b=green, blend_type="ADD", clamp_result=False)
    rgb = s.Mix.color(factor=1.0, a=rg.o.result_color, b=blue, blend_type="ADD", clamp_result=False)
    return rgb.o.result_color


def rgb_group():
    with TreeBuilder.shader("Linear RGB from three grids", arrange="simple") as tree:
        mix_rgb(tree.inputs.float("Red"), tree.inputs.float("Green"),
                tree.inputs.float("Blue")) >> tree.outputs.color("RGB")
    return tree.tree


def shade_rgb(red, green, blue):
    """Use the first branch to shade all three grids. Keep all three imports active."""
    for channel in (red, green, blue):
        unit_display_range(channel)
    with red.shader.edit() as branch:
        r = branch.intensity
        g = s.Attribute(attribute_name=green.name).o.factor
        b = s.Attribute(attribute_name=blue.name).o.factor
        # The normalized grid ends just below 1 to keep peak voxels inside alpha limits.
        branch.color = mix_rgb(r / .9999, g / .9999, b / .9999)
        branch.alpha = s.Math.maximum(s.Math.maximum(r, g).o.value, b).o.value * 10
    green.visible = blue.visible = False
