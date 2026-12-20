"""Initial styles for published geometry. The material itself owns the result."""
from dataclasses import dataclass

from cmap import Colormap
from nodebpy import TreeBuilder, shader as s

from ..data_model import ChannelVizModel, Contrast, contrast_stops
from ..io.artifacts import ChannelImportModel
from .colormap import colormap_to_lut, get_colormap, set_color_ramp


@dataclass
class VolumeShader:
    colormap: str | Colormap | None = None
    contrast_limits: Contrast | None = None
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


def apply_style(entry, style):
    """Apply the requested settings directly to the live shader branch."""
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
        set_color_ramp(lut, *colormap_to_lut(palette), "Colormap")
    if isinstance(style, MeshShader):
        if style.attribute is not None:
            target = lut.inputs["Fac"]
            with TreeBuilder.shader(tree, arrange=None, split_inputs=False) as builder:
                reader = s.Attribute(attribute_name=style.attribute)
                reader.node.parent = frame
                reader.node.location = (lut.location.x - 230, lut.location.y)
                builder.link(reader.o.factor, target)
        return
    apply_volume_limits(tree.nodes, key, style.contrast_limits, style.opacity, style.alpha_limits)
    if style.emission is not None:
        socket = tree.nodes[f"[microscopy_shading_{key}]"].inputs["Emission / Scattering"]
        socket.default_value = float(not style.emission)


def apply_volume_limits(nodes, key, contrast, opacity, alpha=None):
    """Apply explicit overrides only, leaving histogram defaults and linked controls intact."""
    for name, limits in (("contrast_limits", contrast), ("alpha_limits", alpha)):
        if limits is None:
            continue
        stops = contrast_stops(limits)
        node = nodes.get(f"[{name}_{key}]")
        if node is not None:
            _set_stops(node.color_ramp, [(x, (1., 1., 1., y)) for x, y in stops], "LINEAR")
    if opacity is not None:
        if opacity < 0:
            raise ValueError("Opacity must be nonnegative")
        node = nodes.get(f"[volume_alpha_{key}]")
        if node is not None:
            node.inputs["Alpha Multiplier"].default_value = 10 * opacity
