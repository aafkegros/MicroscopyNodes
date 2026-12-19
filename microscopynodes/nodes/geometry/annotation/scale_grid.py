from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    BooleanSocket, BundleSocket, CustomGeometryGroup, FloatSocket, GeometrySocket,
    MaterialSocket, ObjectSocket, SocketAccessor,
)
from nodebpy.types import InputBoolean, InputBundle, InputFloat, InputGeometry, InputMaterial, InputObject

from ..utilities.holder_bundle_inputs import HolderBundleInputs
from .grid_verts import GridVerts
from .scale_box import ScaleBox, axis_settings


class ScaleGrid(CustomGeometryGroup):
    """Build the calibrated grid and tick marks around a microscopy dataset."""

    _name = "Scale Grid"

    class _Inputs(SocketAccessor):
        holder: ObjectSocket
        tick_step_unit: FloatSocket
        grid: BooleanSocket
        line_thickness: FloatSocket
        tick_geometry: GeometrySocket
        axis_bundle: BundleSocket
        material: MaterialSocket

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        holder: InputObject = None,
        tick_step_unit: InputFloat = 1.0,
        grid: InputBoolean = True,
        line_thickness: InputFloat = 0.1,
        tick_geometry: InputGeometry = None,
        axis_bundle: InputBundle = None,
        material: InputMaterial = None,
    ):
        super().__init__(**{
            "Holder": holder,
            "Tick Step (unit)": tick_step_unit,
            "Grid": grid,
            "Line thickness": line_thickness,
            "Tick Geometry": tick_geometry,
            "Axis Bundle": axis_bundle,
            "Material": material,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        holder = tree.inputs.object("Holder")
        tick_step_unit = tree.inputs.float("Tick Step (unit)", 1.0, min_value=0.0)
        grid = tree.inputs.boolean("Grid", True)
        line_thickness = tree.inputs.float("Line thickness", 0.1, min_value=0.0)
        tick_geometry = tree.inputs.geometry("Tick Geometry")
        axis_bundle = tree.inputs.bundle("Axis Bundle")
        material = tree.inputs.material("Material")
        geometry = tree.outputs.geometry("Geometry")

        settings = HolderBundleInputs(holder=holder).props(label="Holder Bundle Inputs")
        scale = settings.o.scene_world_scale_base
        unit = g.CombineXYZ(scale, scale, scale).o.vector
        object_scale = g.ObjectInfo(g.SelfObject()).o.scale
        extent = object_scale / unit
        local_unit = unit / object_scale
        box = ScaleBox(extent, local_unit, tick_step_unit, axis_bundle)
        edges = GridVerts(extent, local_unit)
        normal = g.Normal().o.normal
        thickness = line_thickness / 100.0
        lines = (
            g.StoreNamedAttribute.edge.vector(box, name="orig_normal", value=normal)
            >> g.DeleteGeometry.point(selection=g.BooleanMath.nor(edges, grid))
            >> g.MeshToCurve()
            >> g.CurveToMesh(profile_curve=g.Quadrilateral(width=thickness, height=thickness))
        )
        capture = g.CaptureAttribute.point(geometry=box, selection=normal)
        ticks = (
            capture.o.geometry
            >> g.InstanceOnPoints(selection=edges, instance=tick_geometry)
            >> g.StoreNamedAttribute.instance.vector(name="orig_normal", value=capture.o.selection)
            >> g.RealizeInstances()
        )
        culling = axis_settings(axis_bundle)["frontface culling"]
        (
            g.JoinGeometry((ticks, lines))
            >> g.StoreNamedAttribute.point.boolean(name="frontface culling", value=culling)
            >> g.SetMaterial(material=material)
            >> geometry
        )
