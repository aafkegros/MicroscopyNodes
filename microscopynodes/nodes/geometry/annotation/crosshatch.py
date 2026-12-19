from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    CustomGeometryGroup, FloatSocket, GeometrySocket, SocketAccessor,
)
from nodebpy.types import InputFloat


class Crosshatch(CustomGeometryGroup):
    """Build a cross-shaped tick mark for the scale grid."""

    _name = "crosshatch"

    class _Inputs(SocketAccessor):
        size: FloatSocket
        thickness: FloatSocket

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        size: InputFloat = 15.0,
        thickness: InputFloat = 3.0,
    ):
        super().__init__(**{
            "size": size,
            "thickness": thickness,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        size = tree.inputs.float("size", 15.0, min_value=0.0)
        thickness = tree.inputs.float("thickness", 3.0, min_value=0.0)
        geometry = tree.outputs.geometry("Geometry")

        length = (size / 100.0).props(label="tick length per direction")
        width = (thickness / 100.0).props(label="tick thickness scaled down")
        g.JoinGeometry((
            g.Cube(g.CombineXYZ(length, width, width)),
            g.Cube(g.CombineXYZ(width, length, width)),
            g.Cube(g.CombineXYZ(width, width, length)),
        )) >> geometry
