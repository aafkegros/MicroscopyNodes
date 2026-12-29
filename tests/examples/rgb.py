"""Combine three linear intensity grids in one live shader branch."""
import numpy as np
from nodebpy import TreeBuilder, shader as s

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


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


def linear_rgb(image: np.ndarray, *, white: float, srgb: bool) -> np.ndarray:
    """Convert YXC or ZYXC to channel-first linear light with one white level."""
    if image.ndim not in (3, 4) or image.shape[-1] != 3 or not 0 < white < np.inf:
        raise ValueError("Expected RGB with a positive finite white level")
    values = np.asarray(image, dtype=np.float32) / white
    if not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
        raise ValueError("Samples outside the declared range")
    if srgb:
        values = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    return np.moveaxis(values, -1, 0)


def unit_display_range(channel):
    """Keep a static float image prepared in [0, 1] on a common display scale.

    Apply after loading each source, and again after data reload. The importer
    divided these values by the source peak before building its grid.
    """
    inputs = channel.import_node.i
    peak = inputs.original_maximum.socket.default_value
    if not 0.0001 <= peak <= 1:
        raise ValueError("Expected a static unit image with a representable reciprocal peak")
    inputs.vdb_minimum.socket.default_value = 0.
    inputs.vdb_maximum.socket.default_value = 1. / peak
    inputs.normalized.socket.default_value = True


if __name__ == "__main__":
    # Three overlapping fluorescent spots, encoded here with one white level.
    z, y, x = np.ogrid[-10:11, -32:33, -32:33]
    image = np.stack([np.exp(-((x - dx)**2 + (y - dy)**2 + (2*z)**2) / 180)
                      for dx, dy in [(-10, -5), (10, -5), (0, 10)]], axis=-1)
    planes = linear_rgb(image, white=1., srgb=False)
    ds = micn.add_image(planes, channel_axis=0, channel_names=["Red", "Green", "Blue"])
    shade_rgb(*ds.volume.channels.values())
