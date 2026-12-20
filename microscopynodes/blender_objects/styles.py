"""Detached settings and live handles into a shared Blender material."""
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, fields
from math import isfinite
from typing import Literal

import bpy
from cmap import Colormap
from nodebpy import TreeBuilder, shader as s

from ..data_model import ChannelVizModel, Contrast, contrast_stops
from ..io.artifacts import ChannelImportModel
from .shader_edit import ShaderEdit, VolumeShaderEdit, edit_shader
from .colormap import colormap_to_lut, get_colormap, set_color_ramp


AlphaMode = Literal["Linear Alpha", "Constant Alpha"]


@dataclass
class VolumeShader:
    colormap: str | Colormap | None = None
    contrast_limits: Contrast | None = None
    alpha_limits: tuple[float, float] | None = None
    opacity: float | None = None
    emission: bool | None = None
    alpha_mode: AlphaMode | None = None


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


class _Branch:
    """Resolve the current material, frame and slot from the bundle socket on each access."""

    def __init__(self, channel):
        self._channel = channel

    def apply_defaults(self, viz: ChannelVizModel):
        """Reapply panel settings, skipping controls removed from a custom graph."""
        with suppress(KeyError):
            self.attribute.attribute_name = self.attribute.label = self._channel.name
        if viz.cmap is not None:
            with suppress(KeyError):
                self.colormap = viz.cmap

    @property
    def material(self) -> bpy.types.Material:
        return self._channel._representation.material

    @property
    def node_tree(self) -> bpy.types.ShaderNodeTree:
        return self.material.node_tree

    @property
    def _connection(self):
        connection = self._channel._branch
        if connection is None:
            raise ValueError(f"No managed shader connection for {self._channel.name!r}")
        return connection

    @property
    def slot(self) -> int:
        return self._connection[0]

    @property
    def frame(self) -> bpy.types.NodeFrame:
        return self._connection[2]

    def _node(self, role):
        frame = self.frame
        key = frame.get("_MiN_source_id", frame.name[7:-1])
        name = f"[{key}] principled" if role == "principled" else f"[{role}_{key}]"
        node = frame.id_data.nodes.get(name)
        if node is None or node.parent != frame:
            raise KeyError(f"Missing managed shader node {name}")
        return node

    @property
    def attribute(self) -> bpy.types.ShaderNodeAttribute:
        return self._node("channel_load")

    @property
    def color_lut(self) -> bpy.types.ShaderNodeValToRGB:
        return self._node("color_lut")

    @property
    def colormap(self) -> Colormap:
        return _RampPalette(self.color_lut.color_ramp)

    @colormap.setter
    def colormap(self, palette: str | Colormap):
        if isinstance(palette, _RampPalette):
            _set_stops(self.color_lut.color_ramp, palette.points, palette.mode)
        else:
            if isinstance(palette, str):
                palette = get_colormap(palette)
            lut, linear = colormap_to_lut(palette)
            set_color_ramp(self.color_lut, lut, linear, "Colormap")
        self._update_palette_inputs()

    def _update_palette_inputs(self):
        pass


class VolumeBranch(_Branch):
    def apply_defaults(self, viz: ChannelVizModel):
        super().apply_defaults(viz)
        for name in ("contrast_limits", "opacity", "emission"):
            value = getattr(viz, name)
            if value is not None:
                with suppress(KeyError):
                    setattr(self, name, value)

    @property
    def contrast(self) -> bpy.types.ShaderNodeValToRGB:
        return self._node("contrast_limits")

    @property
    def alpha_ramp(self) -> bpy.types.ShaderNodeValToRGB:
        return self._node("alpha_limits")

    @property
    def volume_alpha(self) -> bpy.types.ShaderNodeGroup:
        return self._node("volume_alpha")

    @property
    def microscopy_shading(self) -> bpy.types.ShaderNodeGroup:
        return self._node("microscopy_shading")

    @property
    def contrast_limits(self) -> Contrast:
        stops = [(e.position, e.color[3]) for e in self.contrast.color_ramp.elements]
        if len(stops) == 2 and stops[0][1] == 0 and stops[1][1] == 1:
            return stops[0][0], stops[1][0]
        return stops

    @contrast_limits.setter
    def contrast_limits(self, limits: Contrast):
        points = [(x, (1., 1., 1., y)) for x, y in contrast_stops(limits)]
        _set_stops(self.contrast.color_ramp, points, "LINEAR")

    @property
    def alpha_limits(self) -> tuple[float, float]:
        elements = self.alpha_ramp.color_ramp.elements
        return elements[0].position, elements[-1].position

    @alpha_limits.setter
    def alpha_limits(self, limits: tuple[float, float]):
        points = [(x, (0., 0., 0., y)) for x, y in contrast_stops(limits)]
        _set_stops(self.alpha_ramp.color_ramp, points, "LINEAR")

    @property
    def opacity(self) -> float:
        return self.volume_alpha.inputs["Alpha Multiplier"].default_value / 10

    @opacity.setter
    def opacity(self, value: float):
        if not isfinite(value) or not 0 <= value <= 100:
            raise ValueError("Opacity must be in [0, 100] for the Volume Alpha multiplier")
        self.volume_alpha.inputs["Alpha Multiplier"].default_value = 10 * value

    @property
    def alpha_mode(self) -> AlphaMode:
        return self.volume_alpha.inputs["Alpha Mode"].default_value

    @alpha_mode.setter
    def alpha_mode(self, mode: AlphaMode):
        self.volume_alpha.inputs["Alpha Mode"].default_value = mode

    @property
    def emission(self) -> bool:
        return self.microscopy_shading.inputs["Emission / Scattering"].default_value < .5

    @emission.setter
    def emission(self, value: bool):
        self.microscopy_shading.inputs["Emission / Scattering"].default_value = float(not value)

    def copy(self) -> VolumeShader:
        return VolumeShader(colormap=self.colormap, contrast_limits=self.contrast_limits,
                            alpha_limits=self.alpha_limits, opacity=self.opacity,
                            emission=self.emission, alpha_mode=self.alpha_mode)

    def apply(self, style: VolumeShader):
        if not isinstance(style, VolumeShader):
            raise TypeError("Expected VolumeShader")
        for field in fields(VolumeShader):
            value = getattr(style, field.name)
            if value is not None:
                setattr(self, field.name, value)

    def edit(self) -> AbstractContextManager[VolumeShaderEdit]:
        return edit_shader(VolumeShaderEdit(self))


class MeshBranch(_Branch):
    def apply_defaults(self, viz: ChannelVizModel):
        super().apply_defaults(viz)
        with suppress(KeyError):
            strength = self.principled.inputs["Emission Strength"]
            if strength.default_value in (0., .5):
                strength.default_value = .5 if viz.emission else 0.

    def _update_palette_inputs(self):
        with suppress(KeyError):
            remap = self._node("remap_oid")
            ramp = self.color_lut.color_ramp
            remap.inputs["Revolving Colormap"].default_value = ramp.interpolation == "CONSTANT"
            remap.inputs["# Colors"].default_value = max(len(ramp.elements), 5)

    @property
    def signal_attribute(self) -> bpy.types.ShaderNodeAttribute | None:
        links = self.color_lut.inputs["Fac"].links
        if links and links[0].from_node.type == 'ATTRIBUTE':
            return links[0].from_node
        return None

    @property
    def principled(self):
        return self._node("principled")

    @property
    def filter(self):
        return self._node("filter_geometry_by_attribute")

    def copy(self) -> MeshShader:
        signal = self.signal_attribute
        return MeshShader(attribute=signal.attribute_name if signal else None, colormap=self.colormap)

    def apply(self, style: MeshShader):
        if not isinstance(style, MeshShader):
            raise TypeError("Expected MeshShader")
        if style.colormap is not None:
            self.colormap = style.colormap
        if style.attribute is None:
            return
        signal = self.signal_attribute
        if signal and signal.parent == self.frame and signal != self.attribute:
            signal.attribute_name = style.attribute
            return
        lut = self.color_lut
        with TreeBuilder.shader(self.node_tree, arrange=None, split_inputs=False) as builder:
            reader = s.Attribute(attribute_name=style.attribute)
            reader.node.parent = self.frame
            reader.node.location = (lut.location.x - 230, lut.location.y)
            builder.link(reader.o.factor, lut.inputs["Fac"])

    def edit(self) -> AbstractContextManager[ShaderEdit]:
        return edit_shader(ShaderEdit(self))
