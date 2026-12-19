from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import BundleSocket, CustomGeometryGroup, GeometrySocket, SocketAccessor
from nodebpy.types import InputBundle

from ..combine_channels.nodeMaxOfGrids import MaxOfGrids


class ActiveGridPositions(CustomGeometryGroup):
    """Extract active grid positions as points."""

    _name = "Active Grid Positions"

    class _Inputs(SocketAccessor):
        grid_bundle: BundleSocket

    class _Outputs(SocketAccessor):
        points: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, grid_bundle: InputBundle = None):
        super().__init__(**{"Grid Bundle": grid_bundle})

    def _build_group(self, tree):
        tree._arrange = "simple"

        tree.tree.show_modifier_manage_panel = True

        grid_bundle = tree.inputs.bundle("Grid Bundle")
        points_output = tree.outputs.geometry("Points")

        grid = MaxOfGrids(grid_bundle=grid_bundle).o.grid
        points = g.GridToPoints.float(grid)
        indices = g.CombineXYZ(
            x=points.o.x,
            y=points.o.y,
            z=points.o.z,
        ).o.vector
        points_with_indices = g.StoreNamedAttribute.point.vector(
            geometry=points.o.points,
            name="ix",
            value=indices,
        ).o.geometry
        points_with_values = g.StoreNamedAttribute.point.boolean(
            geometry=points_with_indices,
            name="value",
            value=points.o.value,
        ).o.geometry
        g.DeleteGeometry(
            geometry=points_with_values,
            selection=points.o.is_tile,
        ).o.geometry >> points_output
