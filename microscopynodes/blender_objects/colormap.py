import bpy
from cmap import Color, Colormap


def colormap_to_lut(colormap, max_values=32):
    n_colors = min(max(len(colormap.color_stops), 1), max_values)
    lut = colormap.lut(n_colors)
    # Work around cmap emitting a transparent-black stop for some single-color cases.
    lut = [color for color in lut if list(color) != [0, 0, 0, 0]]
    if not lut:
        lut = [[0, 0, 0, 1]]
    linear = (colormap.interpolation == 'linear')
    return lut, linear


def get_colormap(name, single_color=(1, 1, 1)):
    name = name.lower()
    if name.startswith("black_to_single_color:"):
        return Colormap([
            (0.001, 0.001, 0.001, 1.0),
            Color(name.split(":", 1)[1]),
        ])
    if name.startswith("single_color:"):
        return Colormap([Color(name.split(":", 1)[1])])
    if name == "single_color":
        return Colormap([Color(tuple(single_color))])
    return Colormap(name)


def gamma_to_linear_channel(channel):
    channel = max(0.0, min(1.0, float(channel)))
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def gamma_to_linear_rgba(color):
    rgba = list(color)
    rgb = [gamma_to_linear_channel(channel) for channel in rgba[:3]]
    alpha = rgba[3] if len(rgba) > 3 else 1.0
    return (*rgb, alpha)


def set_color_ramp(ramp_node, lut, linear, name):
    from ..ui.preferences import addon_preferences
    if addon_preferences(bpy.context).invert_color:
        lut = list(reversed(lut))

    while len(ramp_node.color_ramp.elements) > 1:
        ramp_node.color_ramp.elements.remove(ramp_node.color_ramp.elements[0])

    n = len(lut)
    if n == 0:
        return

    if n == 1:
        elem = ramp_node.color_ramp.elements[0]
        elem.position = 0.5
        elem.color = gamma_to_linear_rgba(lut[0])
    else:
        denom = (n - 1) if linear else n
        for ix, color in enumerate(lut):
            if len(ramp_node.color_ramp.elements) <= ix:
                ramp_node.color_ramp.elements.new(ix / denom)
            elem = ramp_node.color_ramp.elements[ix]
            elem.position = ix / denom
            elem.color = gamma_to_linear_rgba(color)

    ramp_node.color_ramp.interpolation = "LINEAR" if linear else "CONSTANT"
    if name.startswith("black_to_single_color:"):
        label = f"Black to {name.split(':', 1)[1]}"
    elif name.startswith("single_color:"):
        label = name.split(":", 1)[1]
    else:
        label = name
    ramp_node.label = label.capitalize()
    return


def _set_stops(ramp, points, interpolation):
    elements = ramp.elements
    while len(elements) > 1:
        elements.remove(elements[-1])
    for i, (position, color) in enumerate(points):
        stop = elements.new(position) if i else elements[0]
        stop.position = position
        stop.color = color
    ramp.interpolation = interpolation


class _RampPalette(Colormap):
    """Detached Blender stops, including manual positions and scene-linear colors."""

    def __init__(self, ramp):
        self.points = [(e.position, tuple(e.color)) for e in ramp.elements]
        self.mode = ramp.interpolation

        def srgb(v):
            v = max(0., min(1., v))
            return 12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055

        super().__init__([
            (x, (srgb(r), srgb(g), srgb(b), a)) for x, (r, g, b, a) in self.points
        ], interpolation=self.mode != "CONSTANT")


def apply_colormap(ramp_node: bpy.types.ShaderNodeValToRGB, palette: str | Colormap) -> None:
    """Apply a named palette or preserve exact Blender stops from a copied style."""
    if isinstance(palette, _RampPalette):
        _set_stops(ramp_node.color_ramp, palette.points, palette.mode)
    else:
        if isinstance(palette, str):
            palette = get_colormap(palette)
        lut, linear = colormap_to_lut(palette)
        set_color_ramp(ramp_node, lut, linear, "Colormap")


def configure_label_colors(remap, ramp):
    remap.inputs["Revolving Colormap"].default_value = ramp.interpolation == "CONSTANT"
    remap.inputs["# Colors"].default_value = max(len(ramp.elements), 5)
