from typing import TYPE_CHECKING, Final

from nodebpy import shader as s
from nodebpy.builder import (
    CustomShaderGroup, FloatSocket, MenuSocket, SocketAccessor,
)
from nodebpy.types import InputFloat

from ...models.types import AlphaMode
from .._menus import MenuLink
from ._compat import compatible_name

GROUP_BUILDER = "nodebpy"
ALPHA_MODE_LINEAR: Final = "Linear Alpha"
ALPHA_MODE_CONSTANT: Final = "Constant Alpha"


class VolumeAlpha(CustomShaderGroup):
    """Compute clipped linear or constant volume alpha from the limits ramp."""

    _name = "Volume Transparency"

    class _Inputs(SocketAccessor):
        value: FloatSocket
        alpha_multiplier: FloatSocket
        alpha_mode: MenuSocket

    class _Outputs(SocketAccessor):
        alpha: FloatSocket
        alpha_intensity_coupling: FloatSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        value: InputFloat = 0.0,
        alpha_multiplier: InputFloat = 1.0,
        alpha_mode: AlphaMode | MenuLink = ALPHA_MODE_LINEAR,
    ):
        super().__init__(**{
            "Value": value,
            "Alpha Multiplier": alpha_multiplier,
            "Alpha Mode": alpha_mode,
        })

    def _group_name(self) -> str:
        return compatible_name(
            self._name, lambda group: group.get("builder") == GROUP_BUILDER,
        )

    def _build_group(self, tree):
        tree._arrange = "simple"
        tree.tree.description = "Compute clipped volume alpha from the alpha limits ramp."

        value = tree.inputs.float(
            "Value",
            description="Normalized voxel intensity used to compute transparency.",
        )
        alpha = tree.inputs.float(
            "Alpha Multiplier",
            default_value=1.0,
            description="Overall transparency strength for the channel. This translates to brightness for emission and density for scattering.",
            min_value=0.0,
            max_value=1000.0,
        )
        alpha_mode = tree.inputs.menu(
            "Alpha Mode",
            default_value="Linear Alpha",
            description="Choose whether alpha follows the alpha limits ramp or stays constant inside those limits.",
            expanded=True,
            optional_label=True,
        )

        alpha_output = tree.outputs.float("Alpha")
        coupling_output = tree.outputs.float("Alpha-Intensity Coupling")

        alpha_switch = s.MenuSwitch.float(
            menu=alpha_mode,
            items={
                ALPHA_MODE_LINEAR: value,
                ALPHA_MODE_CONSTANT: 1.0,
            },
        )

        clip_mask = (value > 0.0) * (value < 1.0)
        alpha_switch.o.output * alpha * clip_mask >> alpha_output
        alpha_switch.o[ALPHA_MODE_LINEAR] >> coupling_output
        tree.tree["builder"] = GROUP_BUILDER
