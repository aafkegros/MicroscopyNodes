from typing import TYPE_CHECKING

from nodebpy import shader as s
from nodebpy.builder import (
    BooleanSocket, ColorSocket, CustomShaderGroup, FloatSocket, ShaderSocket, SocketAccessor,
)
from nodebpy.types import InputBoolean, InputColor, InputFloat

from ._compat import compatible_name
from .nodeNormalizeLuminance import NormalizeLuminance


class MicroscopyShading(CustomShaderGroup):
    """Shade a volume channel with emission, scattering or a mixture of both."""

    _name = "Microscopy Shading"
    _tree_properties = {"color_tag": "SHADER", "default_group_node_width": 180}

    class _Inputs(SocketAccessor):
        color: ColorSocket
        alpha: FloatSocket
        alpha_intensity_coupling: FloatSocket
        force_alpha_color_to_scale_linearly: BooleanSocket
        emission_scattering: FloatSocket

    class _Outputs(SocketAccessor):
        shader: ShaderSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        color: InputColor = (1.0, 1.0, 1.0, 1.0),
        alpha: InputFloat = 1.0,
        alpha_intensity_coupling: InputFloat = 1.0,
        force_alpha_color_to_scale_linearly: InputBoolean = False,
        emission_scattering: InputFloat = 0.0,
    ):
        super().__init__(**{
            "Color": color,
            "Alpha": alpha,
            "Alpha-Intensity Coupling": alpha_intensity_coupling,
            "Force Alpha/Color to scale linearly": force_alpha_color_to_scale_linearly,
            "Emission / Scattering": emission_scattering,
        })

    def _group_name(self) -> str:
        return compatible_name(
            self._name, lambda group: group.interface.items_tree.get("Emission / Scattering") is not None,
        )

    def _build_group(self, tree):
        tree._arrange = "simple"
        shader = tree.outputs.shader("Shader")
        color = tree.inputs.color(
            "Color", (1.0, 1.0, 1.0, 1.0),
            description=(
                "Channel color after LUT mapping."
            ),
        )
        alpha = tree.inputs.float(
            "Alpha", 1.0, min_value=0.0, max_value=100.0,
            description=(
                "Overall channel strength. This translates to brightness for emission and density for "
                "scattering."
            ),
        )
        coupling = tree.inputs.float(
            "Alpha-Intensity Coupling", 1.0, min_value=0.0, max_value=1.0, subtype="FACTOR",
            description=(
                "The amount of intensity coupling, used for normalizing the colormap brightness to "
                "achieve linear values"
            ),
        )
        linear = tree.inputs.boolean(
            "Force Alpha/Color to scale linearly", False,
            description=(
                "With Linear Alpha, set the colormap's HSV Value to 1 while preserving hue and "
                "saturation, so alpha alone controls emission strength. This prevents a matching "
                "linear color ramp and alpha ramp from multiplying intensity twice (for example, 0.5 × "
                "0.5 = 0.25 becomes 1 × 0.5 = 0.5). With Constant Alpha, the color is unchanged. When "
                "disabled, the original colormap brightness and alpha multiply normally. This "
                "normalizes HSV Value, not perceived luminance; scattering, absorption, and display "
                "transforms can still produce a nonlinear appearance."
            ),
        )
        emission_scattering = tree.inputs.float(
            "Emission / Scattering", 0.0, min_value=0.0, max_value=1.0, subtype="FACTOR",
            description=(
                "Slide between emitting light (bright volume, at 0) and scattering light (dark volume, "
                "at 1)"
            ),
        )

        correction = (coupling * linear).props(label="Enable linearity correction")
        normalized = NormalizeLuminance(color, correction).props(label="Ensure linear scaling")
        strength = (alpha / 10.0).props(label="Divide by 10")
        emission = s.Emission(normalized, strength)
        scattering = s.AddShader(
            s.VolumeAbsorption(normalized, alpha),
            s.VolumeScatter(normalized, alpha),
        )
        s.MixShader(emission_scattering, emission, scattering).props(
            label="Emission / Scattering"
        ) >> shader
