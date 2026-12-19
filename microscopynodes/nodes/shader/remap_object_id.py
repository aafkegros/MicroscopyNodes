from typing import TYPE_CHECKING

from nodebpy import shader as s
from nodebpy.builder import (
    BooleanSocket, CustomShaderGroup, FloatSocket, IntegerSocket, SocketAccessor,
)
from nodebpy.types import InputBoolean, InputFloat, InputInteger


class RemapObjectID(CustomShaderGroup):
    """Map label IDs to positions in a continuous or revolving colormap."""

    _name = "Labelmask Remap Switch"

    class _Inputs(SocketAccessor):
        value: FloatSocket
        revolving_colormap: BooleanSocket
        colors: IntegerSocket
        objects: IntegerSocket

    class _Outputs(SocketAccessor):
        fac: FloatSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        value: InputFloat = 0.0,
        revolving_colormap: InputBoolean = True,
        colors: InputInteger = 10,
        objects: InputInteger = 100,
    ):
        super().__init__(**{
            "Value": value,
            "Revolving Colormap": revolving_colormap,
            "# Colors": colors,
            "# Objects": objects,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        value = tree.inputs.float(
            "Value", 0.0,
            description=(
                "Object identifier attribute to remap into a LUT factor."
            ),
        )
        revolving_colormap = tree.inputs.boolean(
            "Revolving Colormap", True,
            description=(
                "Repeat colors cyclically instead of spreading them over all objects."
            ),
        )
        colors = tree.inputs.integer(
            "# Colors", 10, min_value=0, max_value=32,
            description=(
                "Number of LUT colors available for mapping object IDs."
            ),
        )
        objects = tree.inputs.integer(
            "# Objects", 100, min_value=0,
            description=(
                "Highest object ID expected in the labelmask."
            ),
        )
        fac = tree.outputs.float("Fac")

        index = s.Math.truncated_modulo(value, colors).o.value
        cyclic = index.map_range(from_max=colors + 1)
        spread = value.map_range(from_max=objects)
        s.Mix.float(revolving_colormap, spread, cyclic) >> fac
