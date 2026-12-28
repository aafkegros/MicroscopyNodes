from typing import TYPE_CHECKING, Literal

from nodebpy import geometry as g
from nodebpy.builder import (
    CustomGeometryGroup, FloatSocket, FloatSocketGrid, IntegerSocket, MenuSocket,
    SocketAccessor,
)
from nodebpy.types import InputFloat, InputFloatGrid, InputInteger

from ..._menus import MenuLink


class Sharpen(CustomGeometryGroup):
    """Enhance local contrast in a grid."""

    _name = "Sharpen"

    class _Inputs(SocketAccessor):
        grid: FloatSocket | FloatSocketGrid
        mode: MenuSocket
        strength: FloatSocket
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
        mode: Literal["LoBB", "Unsharp Mask"] | MenuLink = "LoBB",
        strength: InputFloat = 1.0,
        width: InputInteger = 1,
        iterations: InputInteger = 1,
    ):
        super().__init__(
            Grid=grid,
            Mode=mode,
            Strength=strength,
            Width=width,
            Iterations=iterations,
        )

    def _build_group(self, tree):
        tree._arrange = "simple"
        tree.tree.description = "Sharpen a float grid using LoBB or an unsharp mask"

        grid = tree.inputs.float(
            "Grid",
            description="Float grid to sharpen",
            hide_value=True,
            structure_type="GRID",
        )
        mode = tree.inputs.menu(
            "Mode",
            default_value="LoBB",
            description="Choose the detail signal used for sharpening",
            expanded=True,
            optional_label=True,
        )
        strength = tree.inputs.float(
            "Strength",
            default_value=1.0,
            description="Amount of sharpening applied",
            min_value=0.0,
        )
        width = tree.inputs.integer(
            "Width",
            default_value=1,
            description="Box blur radius used by both sharpening modes",
            min_value=1,
        )
        iterations = tree.inputs.integer(
            "Iterations",
            default_value=1,
            description="Number of box blur passes used by both sharpening modes",
            min_value=1,
        )
        output = tree.outputs.float(
            "Grid",
            description="Sharpened float grid",
            structure_type="GRID",
        )

        blurred = g.GridMean.float(
            grid=grid,
            width=width,
            iterations=iterations,
        ).o.grid
        lobb = g.GridLaplacian(grid=blurred).o.laplacian
        lobb_sharpen = grid - strength * lobb
        unsharp_mask = grid + strength * (grid - blurred)
        g.MenuSwitch.float(
            menu=mode,
            items={
                "LoBB": lobb_sharpen,
                "Unsharp Mask": unsharp_mask,
            },
        ).o.output >> output
