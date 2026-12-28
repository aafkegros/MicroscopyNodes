"""Detached settings and live handles into a shared Blender material."""
from contextlib import AbstractContextManager, suppress
from dataclasses import fields
from math import isfinite

import bpy
from cmap import Colormap
from nodebpy import TreeBuilder, shader as s

from ..models import MeshShader, VolumeShader
from ..models.shader import contrast_stops
from ..models.types import AlphaMode, ColormapLike, Contrast
from .shader_edit import ShaderEdit, VolumeShaderEdit, edit_shader
from .colormap import _RampColormap, _set_stops, apply_colormap, configure_label_colors


class _Branch:
    """Resolve the current material, frame and slot from the bundle socket on each access."""

    def __init__(self, channel):
        self._channel = channel

    def _apply_palette(self, shader: MeshShader | VolumeShader):
        """Reapply panel settings, skipping controls removed from a custom graph."""
        with suppress(KeyError):
            self.attribute.attribute_name = self.attribute.label = self._channel.name
        if shader.colormap is not None:
            with suppress(KeyError):
                self.colormap = shader.colormap

    @property
    def material(self) -> bpy.types.Material:
        """Blender material shared by the channels on this object."""
        return self._channel._representation.material

    @property
    def node_tree(self) -> bpy.types.ShaderNodeTree:
        """Shared shader tree containing this branch and the material output."""
        return self.material.node_tree

    @property
    def _connection(self):
        connection = self._channel._branch
        if connection is None:
            raise ValueError(f"No managed shader connection for {self._channel.name!r}")
        return connection

    @property
    def slot(self) -> int:
        """Current zero-based input index on the volume or mesh shader combiner."""
        return self._connection[0]

    @property
    def frame(self) -> bpy.types.NodeFrame:
        """Blender node frame containing this channel’s managed shader nodes."""
        return self._connection[2]

    @property
    def _identifier(self) -> str:
        frame = self.frame
        return frame.get("_MiN_branch_id", frame.get("_MiN_source_id", frame.name[7:-1]))

    def _node(self, role):
        frame = self.frame
        key = self._identifier
        name = f"[{key}] principled" if role == "principled" else f"[{role}_{key}]"
        node = frame.id_data.nodes.get(name)
        if node is None or node.parent != frame:
            raise KeyError(f"Missing managed shader node {name}")
        return node

    @property
    def attribute(self) -> bpy.types.ShaderNodeAttribute:
        """Attribute node that reads the channel grid or mesh selection attribute."""
        return self._node("channel_load")

    @property
    def color_lut(self) -> bpy.types.ShaderNodeValToRGB:
        """Blender Color Ramp node that maps the branch signal to color."""
        return self._node("color_lut")

    @property
    def colormap(self) -> Colormap:
        """Read the Blender ramp. Assign a name, Colormap or any single cmap gradient."""
        return _RampColormap(self.color_lut.color_ramp)

    @colormap.setter
    def colormap(self, palette: ColormapLike | Colormap):
        apply_colormap(self.color_lut, palette)
        self._update_palette_inputs()

    def _update_palette_inputs(self):
        pass


class VolumeBranch(_Branch):
    """Live shading controls for one grid in the object’s shared material."""

    def _apply_defaults(self, shader: VolumeShader):
        self._apply_palette(shader)
        for name in ("contrast_limits", "opacity", "emission"):
            value = getattr(shader, name)
            if value is not None:
                with suppress(KeyError):
                    setattr(self, name, value)

    @property
    def contrast(self) -> bpy.types.ShaderNodeValToRGB:
        """Color Ramp node whose alpha values encode the intensity transfer curve."""
        return self._node("contrast_limits")

    @property
    def alpha_ramp(self) -> bpy.types.ShaderNodeValToRGB:
        """Color Ramp node controlling the opacity response to intensity."""
        return self._node("alpha_limits")

    @property
    def volume_alpha(self) -> bpy.types.ShaderNodeGroup:
        """Volume Alpha group with the alpha mode and opacity multiplier inputs."""
        return self._node("volume_alpha")

    @property
    def microscopy_shading(self) -> bpy.types.ShaderNodeGroup:
        """Shader group that combines color and alpha into the volume shader."""
        return self._node("microscopy_shading")

    @property
    def contrast_limits(self) -> Contrast:
        """Intensity range or transfer curve on the live contrast ramp.

        Assign a `(low, high)` tuple to map those intensities to zero and one,
        or a list of 2–32 `(position, value)` pairs with increasing positions.
        Both coordinates use the range [0, 1]. Reading a two-stop zero-to-one
        ramp returns the tuple form.
        """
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
        """First and last opacity ramp positions in [0, 1]. Assignment replaces the ramp with a linear fade."""
        elements = self.alpha_ramp.color_ramp.elements
        return elements[0].position, elements[-1].position

    @alpha_limits.setter
    def alpha_limits(self, limits: tuple[float, float]):
        points = [(x, (0., 0., 0., y)) for x, y in contrast_stops(limits)]
        _set_stops(self.alpha_ramp.color_ramp, points, "LINEAR")

    @property
    def opacity(self) -> float:
        """Opacity multiplier from 0 to 100. Assignment updates this branch’s Volume Alpha node."""
        return self.volume_alpha.inputs["Alpha Multiplier"].default_value / 10

    @opacity.setter
    def opacity(self, value: float):
        if not isfinite(value) or not 0 <= value <= 100:
            raise ValueError("Opacity must be in [0, 100] for the Volume Alpha multiplier")
        self.volume_alpha.inputs["Alpha Multiplier"].default_value = 10 * value

    @property
    def alpha_mode(self) -> AlphaMode:
        """Opacity response to intensity, either `Linear Alpha` or `Constant Alpha`."""
        return self.volume_alpha.inputs["Alpha Mode"].default_value

    @alpha_mode.setter
    def alpha_mode(self, mode: AlphaMode):
        self.volume_alpha.inputs["Alpha Mode"].default_value = mode

    @property
    def emission(self) -> bool:
        """Use emission when true and scattering when false for this volume branch."""
        return self.microscopy_shading.inputs["Emission / Scattering"].default_value < .5

    @emission.setter
    def emission(self, value: bool):
        self.microscopy_shading.inputs["Emission / Scattering"].default_value = float(not value)

    def copy(self) -> VolumeShader:
        """Capture managed settings as a detached style that another volume channel can apply."""
        return VolumeShader(colormap=self.colormap, contrast_limits=self.contrast_limits,
                            alpha_limits=self.alpha_limits, opacity=self.opacity,
                            emission=self.emission, alpha_mode=self.alpha_mode)

    def apply(self, style: VolumeShader) -> None:
        """Update only the shader settings supplied in style."""
        if not isinstance(style, VolumeShader):
            raise TypeError("Expected VolumeShader")
        for field in fields(VolumeShader):
            value = getattr(style, field.name)
            if value is not None:
                setattr(self, field.name, value)

    def edit(self) -> AbstractContextManager[VolumeShaderEdit]:
        """Open this material in nodebpy and connect the edited sockets on successful exit."""
        return edit_shader(VolumeShaderEdit(self))


class MeshBranch(_Branch):
    """Live shading controls for one geometry channel in the object’s shared material."""

    def _apply_defaults(self, shader: MeshShader):
        self._apply_palette(shader)
        with suppress(KeyError):
            strength = self.principled.inputs["Emission Strength"]
            if strength.default_value in (0., .5):
                self.emission = bool(shader.emission)

    def _update_palette_inputs(self):
        with suppress(KeyError):
            configure_label_colors(self._node("remap_oid"), self.color_lut.color_ramp)

    @property
    def emission(self) -> bool:
        """Whether the Principled emission strength is positive. Setting uses 0.5 or 0."""
        return self.principled.inputs["Emission Strength"].default_value > 0.

    @emission.setter
    def emission(self, value: bool):
        self.principled.inputs["Emission Strength"].default_value = .5 if value else 0.

    @property
    def signal_attribute(self) -> bpy.types.ShaderNodeAttribute | None:
        """Attribute node directly feeding the color ramp factor, or `None` for other connections."""
        links = self.color_lut.inputs["Fac"].links
        if links and links[0].from_node.type == 'ATTRIBUTE':
            return links[0].from_node
        return None

    @property
    def principled(self) -> bpy.types.ShaderNodeBsdfPrincipled:
        """Principled BSDF node used to shade this mesh channel."""
        return self._node("principled")

    @property
    def filter(self) -> bpy.types.ShaderNodeGroup:
        """Shader group that restricts this branch to the channel’s geometry."""
        return self._node("filter_geometry_by_attribute")

    def copy(self) -> MeshShader:
        """Capture managed settings as a detached style that another mesh channel can apply."""
        signal = self.signal_attribute
        style = MeshShader(attribute=signal.attribute_name if signal else None, colormap=self.colormap)
        # Custom strengths and removed Principled nodes have no boolean equivalent.
        with suppress(KeyError):
            strength = self.principled.inputs["Emission Strength"].default_value
            if strength in (0., .5):
                style.emission = bool(strength)
        return style

    def apply(self, style: MeshShader) -> None:
        """Update only the shader settings supplied in style."""
        if not isinstance(style, MeshShader):
            raise TypeError("Expected MeshShader")
        if style.colormap is not None:
            self.colormap = style.colormap
        if style.emission is not None:
            self.emission = style.emission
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
        """Open this material in nodebpy and connect the edited sockets on successful exit."""
        return edit_shader(ShaderEdit(self))
