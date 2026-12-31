"""Build the packed XYZ branch of the shared grid importer."""
from collections.abc import Sequence
from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.types import InputInteger, InputObject, InputString
from nodebpy.builder import (
    CustomGeometryGroup, GeometrySocket, IntegerSocket, ObjectSocket, SocketAccessor,
    StringSocket,
)


class PackedVolume(CustomGeometryGroup):
    """Unpack a microscopy volume from the holder's vertex coordinates."""

    _name = "Unpack Microscopy Volume"

    class _Inputs(SocketAccessor):
        holder: ObjectSocket
        vertex_offset: IntegerSocket
        size_x: IntegerSocket
        size_y: IntegerSocket
        size_z: IntegerSocket
        grid_name: StringSocket

    class _Outputs(SocketAccessor):
        volume: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, holder: InputObject, vertex_offset: InputInteger,
                 size: Sequence[InputInteger], grid_name: InputString):
        super().__init__(Holder=holder, **{
            "Vertex Offset": vertex_offset, "Grid Name": grid_name,
            **dict(zip(("Size X", "Size Y", "Size Z"), size)),
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        holder = tree.inputs.object("Holder")
        offset = tree.inputs.integer("Vertex Offset", 0, min_value=0)
        size = [tree.inputs.integer("Size " + axis, 1, min_value=1) for axis in "XYZ"]
        name = tree.inputs.string("Grid Name", default_value="data")
        unpack_volume_data(holder, offset, size, name) >> tree.outputs.geometry("Volume")


def unpack_volume_data(holder, vertex_offset, size, grid_name):
    topology = g.CubeGridTopology(
        resolution_x=size[0], resolution_y=size[1], resolution_z=size[2],
        bounds_min=(0., 0., 0.), bounds_max=g.CombineXYZ(*size).o.vector,
    ).o.topology
    # The holder stores X fastest, in local indices of the loaded box.
    voxel = g.VoxelIndex().o
    row = g.IntegerMath.add(voxel.y, g.IntegerMath.multiply(voxel.z, size[1]).o.value).o.value
    index = g.IntegerMath.add(voxel.x, g.IntegerMath.multiply(row, size[0]).o.value).o.value
    vertex = g.IntegerMath.add(vertex_offset, g.IntegerMath.divide_floor(index, 3).o.value).o.value
    packed = g.SampleIndex.point.vector(
        geometry=packed_geometry(holder),
        value=g.Position().o.position,
        index=vertex,
    ).o.value
    xyz = g.SeparateXYZ(vector=packed).o
    value = g.IndexSwitch.float(
        index=g.IntegerMath.modulo(index, 3).o.value, items=[xyz.x, xyz.y, xyz.z],
    ).o.output
    grid = g.FieldToGrid.float(topology=topology, items={"Data": value}).node.outputs["Data"]
    return g.StoreNamedGrid.float(name=grid_name, grid=grid).o.volume


def packed_geometry(holder):
    bundle = g.GetGeometryBundle(geometry=g.ObjectInfo(object=holder).o.geometry)
    volume_data = g.SeparateBundle(bundle=bundle.o.bundle, define_signature=True)
    volume_data.node.bundle_items.new("GEOMETRY", "Packed Volume Data")
    return volume_data.node.outputs["Packed Volume Data"]
