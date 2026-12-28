"""Composable shading paths for the active nodebpy shader tree."""
from dataclasses import dataclass
from math import isfinite

from cmap import Colormap
from nodebpy import shader as s
from nodebpy.builder import ShaderSocket
from nodebpy.types import InputFloat

from ...blender_objects.colormap import apply_colormap
from ...models.shader import contrast_stops
from ...models.types import AlphaMode, ColormapLike, Contrast
from ...handle_blender_structs.node_handling import expand_node_ui
from .microscopy_shading import MicroscopyShading
from .volume_alpha import VolumeAlpha


@dataclass(frozen=True)
class VolumeShaderNodes:
    """Live nodebpy nodes created by volume_shader, with an unconnected output."""
    contrast: s.ColorRamp
    alpha_ramp: s.ColorRamp
    volume_alpha: VolumeAlpha
    color_lut: s.ColorRamp
    shading: MicroscopyShading

    @property
    def shader(self) -> ShaderSocket:
        """Volume shader output socket ready to connect in the active material."""
        return self.shading.o.shader


@dataclass(frozen=True)
class MeshShaderNodes:
    """Live nodebpy nodes created by mesh_shader, before any channel filtering."""
    color_lut: s.ColorRamp
    principled: s.PrincipledBSDF

    @property
    def shader(self) -> ShaderSocket:
        """Principled BSDF output socket before channel filtering."""
        return self.principled.o.bsdf


def volume_shader(
    intensity: InputFloat, *, colormap: ColormapLike | Colormap | None = None,
    contrast_limits: Contrast = (0., 1.), alpha_limits: tuple[float, float] = (0., 1.),
    opacity: float = 1., alpha_mode: AlphaMode = "Linear Alpha", emission: bool = True,
) -> VolumeShaderNodes:
    """Map normalized intensity to color and opacity in the active shader tree.

    Pass a range or a list of (position, value) pairs for contrast. Alpha samples
    the original intensity independently. Connect the returned .shader yourself.
    """
    if not isfinite(opacity) or not 0 <= opacity <= 100:
        raise ValueError("Opacity must be in [0, 100] for the Volume Alpha multiplier")
    if alpha_mode not in ("Linear Alpha", "Constant Alpha"):
        raise ValueError("Use Linear Alpha or Constant Alpha")
    colors = [(x, (1., 1., 1., y)) for x, y in contrast_stops(contrast_limits)]
    alphas = [(x, (0., 0., 0., y)) for x, y in contrast_stops(alpha_limits)]
    contrast = s.ColorRamp(intensity, items=colors).props(
        label="Color contrast Limits", width=1000, hide_outputs=["Color"],
    )
    limits = s.ColorRamp(intensity, items=alphas).props(
        label="Alpha Limits", width=1000, hide_outputs=["Color"],
    )
    alpha = VolumeAlpha(
        value=limits.o.alpha, alpha_multiplier=10 * opacity, alpha_mode=alpha_mode,
    ).props(width=300)
    lut = s.ColorRamp(contrast.o.alpha).props(width=300, hide_outputs=["Alpha"])
    if colormap is not None:
        apply_colormap(lut.node, colormap)
    shading = MicroscopyShading(
        color=lut.o.color, alpha=alpha.o.alpha,
        alpha_intensity_coupling=alpha.o.alpha_intensity_coupling,
        emission_scattering=float(not emission),
    ).props(width=300)
    for socket in (shading.i.color, shading.i.alpha, shading.i.alpha_intensity_coupling):
        socket.socket.hide_value = True
    for part in (contrast, alpha, shading):
        expand_node_ui(part.node)
    return VolumeShaderNodes(contrast, limits, alpha, lut, shading)


def mesh_shader(
    intensity: InputFloat = 1., *, colormap: ColormapLike | Colormap | None = None,
    emission: bool = True,
) -> MeshShaderNodes:
    """Color a Principled BSDF from a scalar. Omit intensity for a solid color.

    The caller owns any attribute lookup, label remapping or geometry filtering.
    """
    lut = s.ColorRamp(factor=intensity).props(width=300, hide_outputs=["Alpha"])
    if colormap is not None:
        apply_colormap(lut.node, colormap)
    principled = s.PrincipledBSDF(
        base_color=lut.o.color, emission_color=lut.o.color, alpha=0.8,
        emission_strength=.5 if emission else 0.,
    )
    return MeshShaderNodes(lut, principled)
