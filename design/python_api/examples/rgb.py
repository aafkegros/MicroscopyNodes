"""Standalone nodebpy shader group for three linear intensities in [0, 1]."""
from nodebpy import TreeBuilder, shader as s


def rgb_group():
    with TreeBuilder.shader("Linear RGB from three grids", arrange="simple") as tree:
        red = s.CombineColor.rgb(red=tree.inputs.float("Red")).o.color
        green = s.CombineColor.rgb(green=tree.inputs.float("Green")).o.color
        blue = s.CombineColor.rgb(blue=tree.inputs.float("Blue")).o.color
        rg = s.Mix.color(factor=1.0, a=red, b=green, blend_type="ADD", clamp_result=False)
        rgb = s.Mix.color(factor=1.0, a=rg.o.result_color, b=blue, blend_type="ADD", clamp_result=False)
        rgb.o.result_color >> tree.outputs.color("RGB")
    return tree.tree
