from typing import TYPE_CHECKING

from nodebpy import shader as s
from nodebpy.builder import (
    BooleanSocket, CustomShaderGroup, FloatSocket, SocketAccessor,
)
from nodebpy.types import InputBoolean, InputFloat


class IgnoreExtremes(CustomShaderGroup):
    """Filter the zero and one endpoints of a normalized value."""

    _name = "Ignore Extremes"

    class _Inputs(SocketAccessor):
        value: FloatSocket
        ignore_0: BooleanSocket
        ignore_1: BooleanSocket

    class _Outputs(SocketAccessor):
        value: FloatSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        value: InputFloat = 0.0,
        ignore_0: InputBoolean = True,
        ignore_1: InputBoolean = False,
    ):
        super().__init__(**{
            "Value": value,
            "Ignore 0": ignore_0,
            "Ignore 1": ignore_1,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        value = tree.inputs.float("Value", 0.0)
        ignore_0 = tree.inputs.boolean("Ignore 0", True)
        ignore_1 = tree.inputs.boolean("Ignore 1", False)
        result = tree.outputs.float("Value")

        lower = s.Math.subtract(ignore_0, 1.0)
        upper = s.Math.less_than(ignore_1, 0.5).o.value + 1.0
        (value > lower) * (value < upper) >> result
