from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import CustomGeometryGroup, GeometrySocket, SocketAccessor
from nodebpy.types import InputGeometry


class AlignTextToActiveCamera(CustomGeometryGroup):
    """Orient text geometry toward the active camera."""

    _name = "Align Text To Active Camera"

    class _Inputs(SocketAccessor):
        geometry: GeometrySocket

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, geometry: InputGeometry = None):
        super().__init__(Geometry=geometry)

    def _build_group(self, tree):
        tree._arrange = "simple"

        geometry = tree.inputs.geometry("Geometry")
        output = tree.outputs.geometry("Geometry")

        camera_rotation = g.ObjectInfo(
            object=g.ActiveCamera().o.active_camera,
            transform_space="RELATIVE",
        ).o.rotation
        g.TransformGeometry(
            geometry=geometry,
            rotation=camera_rotation,
        ).o.geometry >> output
