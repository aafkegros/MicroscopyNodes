import math
from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    BundleSocket, CustomGeometryGroup, FloatSocket, GeometrySocket, SocketAccessor,
    VectorSocket,
)
from nodebpy.types import InputBundle, InputFloat, InputVector

AXIS_ITEM_NAMES = [
    "frontface culling",
    "xy bottom",
    "yz bottom",
    "zx bottom",
    "xy top",
    "yz top",
    "zx top",
]


def axis_settings(bundle):
    axes = g.SeparateBundle(bundle)
    return {name: axes.items.boolean(name).output for name in AXIS_ITEM_NAMES}


class ScaleBox(CustomGeometryGroup):
    """Build the selected faces of the scale grid at the requested spacing."""

    _name = "_scalebox"

    class _Inputs(SocketAccessor):
        extent_unit: VectorSocket
        world_per_unit: VectorSocket
        tick_step_unit: FloatSocket
        axis_bundle: BundleSocket

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        extent_unit: InputVector = (7.0, 5.0, 4.0),
        world_per_unit: InputVector = (1e-6, 1e-6, 1e-6),
        tick_step_unit: InputFloat = 1.0,
        axis_bundle: InputBundle = None,
    ):
        super().__init__(**{
            "Extent (unit)": extent_unit,
            "World per Unit": world_per_unit,
            "Tick Step (unit)": tick_step_unit,
            "Axis Bundle": axis_bundle,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        extent_unit = tree.inputs.vector("Extent (unit)", (7.0, 5.0, 4.0), min_value=0.0, max_value=10_000_000.0)
        world_per_unit = tree.inputs.vector("World per Unit", (0.000001, 0.000001, 0.000001), min_value=0.0)
        tick_step_unit = tree.inputs.float("Tick Step (unit)", 1.0, min_value=0.0)
        axis_bundle = tree.inputs.bundle("Axis Bundle")
        geometry = tree.outputs.geometry("Geometry")

        axes = axis_settings(axis_bundle)
        step = g.CombineXYZ(tick_step_unit, tick_step_unit, tick_step_unit)
        extent = extent_unit * world_per_unit
        origin = extent * (-0.5, -0.5, -0.5)
        intervals = (extent_unit / step).ceil()
        vertices = intervals + (1.0, 1.0, 1.0)
        size = intervals * step * world_per_unit
        half_pi = math.pi / 2
        planes = (
            ("xy", size.x, size.y, vertices.x, vertices.y, (0, 0, 0), (0, 0, 1)),
            ("yz", size.y, size.z, vertices.y, vertices.z, (half_pi, 0, half_pi), (1, 0, 0)),
            ("zx", size.z, size.x, vertices.z, vertices.x, (0, -half_pi, -half_pi), (0, 1, 0)),
        )
        faces = []
        for side in ("bottom", "top"):
            for name, width, height, nx, ny, rotation, normal in planes:
                grid = g.Grid(size_x=width, size_y=height, vertices_x=nx, vertices_y=ny)
                if side == "bottom":
                    face = g.TransformGeometry(g.FlipFaces(grid), rotation=rotation)
                    corner = g.BoundingBox(face).o.min
                else:
                    face = g.TransformGeometry(grid, translation=extent * normal, rotation=rotation)
                    corner = g.BoundingBox(face).o.min * tuple(1 - v for v in normal)
                aligned = g.SetPosition(face, offset=origin - corner)
                faces.append(g.DeleteGeometry.point(aligned, ~axes[f"{name} {side}"]))

        # Clip the last interval on each axis to the calibrated extent.
        limit = extent * (0.5, 0.5, 0.5)
        (
            g.JoinGeometry(tuple(reversed(faces)))
            >> g.SetPosition(position=g.Position().o.position.min(limit))
            >> g.MergeByDistance()
            >> geometry
        )
