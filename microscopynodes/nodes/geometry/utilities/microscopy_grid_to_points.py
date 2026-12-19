from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import CustomGeometryGroup, FloatSocket, FloatSocketGrid, GeometrySocket, SocketAccessor
from nodebpy.types import InputFloat, InputFloatGrid


class MicroscopyGridToPoints(CustomGeometryGroup):
    """Convert a microscopy grid to points."""

    _name = "Microscopy Grid to Points"

    class _Inputs(SocketAccessor):
        grid: FloatSocket | FloatSocketGrid

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, grid: InputFloat | InputFloatGrid = 0.0):
        super().__init__(Grid=grid)

    def _build_group(self, tree):
        tree._arrange = "simple"

        tree.tree.show_modifier_manage_panel = True

        grid = tree.inputs.float("Grid", hide_value=True)
        geometry = tree.outputs.geometry("Geometry")

        points = g.GridToPoints.float(grid)
        delete = g.DeleteGeometry(
            geometry=points.o.points,
            selection=g.BooleanMath.l_or(
                points.o.is_tile,
                g.Math.less_than(points.o.value, 0.0001).o.value,
            ).o.boolean,
        )

        delete.o.geometry >> geometry
