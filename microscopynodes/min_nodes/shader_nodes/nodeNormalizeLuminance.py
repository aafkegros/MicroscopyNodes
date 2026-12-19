from typing import TYPE_CHECKING

from nodebpy import shader as s
from nodebpy.builder import (
    ColorSocket, CustomShaderGroup, FloatSocket, SocketAccessor,
)
from nodebpy.types import InputColor, InputFloat

from ._compat import compatible_name


class NormalizeLuminance(CustomShaderGroup):
    """Normalize a channel color using the alpha-intensity coupling."""

    _name = "Normalize Luminance"
    _color_tag = "VECTOR"

    class _Inputs(SocketAccessor):
        color: ColorSocket
        alpha_intensity_coupling: FloatSocket

    class _Outputs(SocketAccessor):
        color: ColorSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        color: InputColor = (0.0, 0.0, 0.0, 1.0),
        alpha_intensity_coupling: InputFloat = 1.0,
    ):
        super().__init__(**{
            "Color": color,
            "Alpha-Intensity Coupling": alpha_intensity_coupling,
        })

    def _group_name(self) -> str:
        return compatible_name(
            self._name, lambda group: group.interface.items_tree.get("Alpha-Intensity Coupling") is not None,
        )

    def _build_group(self, tree):
        tree._arrange = "simple"
        result = tree.outputs.color("Color", (0.0, 0.0, 0.0, 1.0))
        color = tree.inputs.color("Color", (0.0, 0.0, 0.0, 1.0))
        coupling = tree.inputs.float("Alpha-Intensity Coupling", 1.0, min_value=0.0, max_value=1.0, subtype="FACTOR")

        hsv = s.SeparateColor.hsv(color)
        bright = s.CombineColor.hsv(hsv.o.red, hsv.o.green, 1.0)
        s.Mix.vector(coupling, color, bright) >> result
