from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    CustomGeometryGroup, FloatSocket, FloatSocketGrid, IntegerSocket, SocketAccessor,
)
from nodebpy.types import InputFloat, InputFloatGrid, InputInteger


class EdgeBlobDetection(CustomGeometryGroup):
    """Compute the Laplacian response of a blurred grid."""

    _name = "Edge/Blob Detection (LoBB)"

    class _Inputs(SocketAccessor):
        grid: FloatSocket | FloatSocketGrid
        width: IntegerSocket
        iterations: IntegerSocket

    class _Outputs(SocketAccessor):
        grid: FloatSocketGrid

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        grid: InputFloat | InputFloatGrid = 0.0,
        width: InputInteger = 1,
        iterations: InputInteger = 1,
    ):
        super().__init__(Grid=grid, Width=width, Iterations=iterations)

    def _build_group(self, tree):
        tree._arrange = "simple"
        tree.tree.description = (
            "Detect edges and blobs using the Laplacian of a box-blurred grid"
        )

        grid = tree.inputs.float(
            "Grid",
            description="Float grid in which to detect edges and blobs",
            hide_value=True,
            structure_type="GRID",
        )
        width = tree.inputs.integer(
            "Width",
            default_value=1,
            description="Box blur radius in voxels",
            min_value=1,
        )
        iterations = tree.inputs.integer(
            "Iterations",
            default_value=1,
            description="Number of box blur passes applied before the Laplacian",
            min_value=1,
        )
        output = tree.outputs.float(
            "Grid",
            description="Laplacian response of the blurred grid",
            structure_type="GRID",
        )

        blurred = g.GridMean.float(
            grid=grid,
            width=width,
            iterations=iterations,
        ).o.grid
        g.GridLaplacian(grid=blurred).o.laplacian >> output
