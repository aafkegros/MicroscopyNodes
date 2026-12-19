"""Initial styles for published geometry. The material itself owns the result."""
from dataclasses import dataclass

from cmap import Colormap

from ..data_model import ChannelVizModel
from ..io.artifacts import ChannelImportModel
from ..min_nodes.shader_nodes.handle_cmap import colormap_to_lut, get_colormap, set_color_ramp


@dataclass
class VolumeShader:
    colormap: str | Colormap | None = None
    contrast_limits: tuple[float, float] | list[tuple[float, float]] | None = None
    alpha_limits: tuple[float, float] | None = None
    opacity: float | None = None
    emission: bool | None = None


@dataclass
class MeshShader:
    attribute: str | None = None
    colormap: str | Colormap | None = None


@dataclass
class Output:
    """Transient arguments for the same branch builders used by GUI imports."""
    name: str
    identifier: str
    slot: int
    viz: ChannelVizModel
    metadata: dict

    def import_for(self, kind):
        return ChannelImportModel(metadata=self.metadata)


def _set_stops(ramp, points, interpolation):
    elements = ramp.elements
    while len(elements) > 1:
        elements.remove(elements[-1])
    for i, (position, color) in enumerate(points):
        stop = elements.new(position) if i else elements[0]
        stop.position = position
        stop.color = color
    ramp.interpolation = interpolation


def _remember(ramp, undo):
    points = [(e.position, tuple(e.color)) for e in ramp.elements]
    undo.callback(_set_stops, ramp, points, ramp.interpolation)


def apply_style(entry, style, undo):
    """Update only requested controls, retaining their previous values until commit."""
    if style is None:
        return
    branch = entry._branch
    if branch is None:
        raise ValueError("No managed shader branch for this output")
    frame = branch[2]
    tree = frame.id_data
    key = frame.get("_MiN_source_id", frame.name[7:-1])
    lut = tree.nodes[f"[color_lut_{key}]"]
    if style.colormap is not None:
        palette = style.colormap
        if isinstance(palette, str):
            palette = get_colormap(palette)
        _remember(lut.color_ramp, undo)
        set_color_ramp(lut, *colormap_to_lut(palette), "Colormap")
    if isinstance(style, MeshShader):
        if style.attribute is not None:
            target = lut.inputs["Fac"]
            if target.is_linked:
                undo.callback(tree.links.new, target.links[0].from_socket, target)
            reader = tree.nodes.new("ShaderNodeAttribute")
            reader.attribute_name = style.attribute
            reader.parent = frame
            reader.location = (lut.location.x - 230, lut.location.y)
            tree.links.new(reader.outputs["Fac"], target)
        return
    for name, limits in (("contrast_limits", style.contrast_limits), ("alpha_limits", style.alpha_limits)):
        if limits is None:
            continue
        stops = limits if isinstance(limits, list) else [(limits[0], 0.), (limits[1], 1.)]
        if (not 2 <= len(stops) <= 32 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in stops)
                or any(a[0] >= b[0] for a, b in zip(stops, stops[1:]))):
            raise ValueError("Use 2–32 increasing stops and values in [0, 1]")
        ramp = tree.nodes[f"[{name}_{key}]"].color_ramp
        _remember(ramp, undo)
        _set_stops(ramp, [(x, (1., 1., 1., y)) for x, y in stops], "LINEAR")
    if style.opacity is not None:
        if style.opacity < 0:
            raise ValueError("Opacity must be nonnegative")
        socket = tree.nodes[f"[volume_alpha_{key}]"].inputs["Alpha Multiplier"]
        undo.callback(setattr, socket, "default_value", socket.default_value)
        socket.default_value = 10 * style.opacity
    if style.emission is not None:
        socket = tree.nodes[f"[microscopy_shading_{key}]"].inputs["Emission / Scattering"]
        undo.callback(setattr, socket, "default_value", socket.default_value)
        socket.default_value = float(not style.emission)
