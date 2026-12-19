from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    BooleanSocket, CustomGeometryGroup, SocketAccessor, VectorSocket,
)
from nodebpy.types import InputVector


class GridVerts(CustomGeometryGroup):
    """Select scale grid vertices that lie on box edges."""

    _name = "_grid_verts"

    class _Inputs(SocketAccessor):
        extent_unit: VectorSocket
        world_per_unit: VectorSocket

    class _Outputs(SocketAccessor):
        boolean: BooleanSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        extent_unit: InputVector = (7.0, 5.0, 4.0),
        world_per_unit: InputVector = (1e-6, 1e-6, 1e-6),
    ):
        super().__init__(**{
            "Extent (unit)": extent_unit,
            "World per Unit": world_per_unit,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        extent_unit = tree.inputs.vector("Extent (unit)", (7.0, 5.0, 4.0), min_value=0.0, max_value=10_000_000.0)
        world_per_unit = tree.inputs.vector("World per Unit", (0.000001, 0.000001, 0.000001), min_value=0.0)
        boolean = tree.outputs.boolean("Boolean")

        position = g.Position().o.position
        extent = extent_unit * world_per_unit
        low = extent * (-0.5, -0.5, -0.5)
        high = extent * (0.5, 0.5, 0.5)

        def boundary(coord, start, end):
            return g.Compare.float.equal(coord, start, 0.001).o.result | g.Compare.float.equal(coord, end, 0.001)

        x = boundary(position.x, low.x, high.x)
        y = boundary(position.y, low.y, high.y)
        z = boundary(position.z, low.z, high.z)
        ((x & y) | (y & z) | (z & x)) >> boolean
