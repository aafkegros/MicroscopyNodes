from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import CustomGeometryGroup, FloatSocket, FloatSocketGrid, SocketAccessor
from nodebpy.types import InputFloat, InputFloatGrid


class GradientMagnitude(CustomGeometryGroup):
    """Compute the magnitude of the spatial gradient of a grid."""

    _name = "Gradient Magnitude"

    class _Inputs(SocketAccessor):
        grid: FloatSocket | FloatSocketGrid

    class _Outputs(SocketAccessor):
        grid: FloatSocketGrid

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, grid: InputFloat | InputFloatGrid = 0.0):
        super().__init__(Grid=grid)

    def _build_group(self, tree):
        tree._arrange = "simple"
        tree.tree.description = "Measure local edge strength from the grid gradient"

        grid = tree.inputs.float(
            "Grid",
            description="Float grid in which to measure edge strength",
            hide_value=True,
            structure_type="GRID",
        )
        output = tree.outputs.float(
            "Grid",
            description="Magnitude of the grid gradient",
            structure_type="GRID",
        )

        gradient = g.GridGradient(grid=grid).o.gradient
        g.VectorMath.length(vector=gradient).o.value >> output
