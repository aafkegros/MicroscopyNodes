"""Build the packed XYZ branch of the shared grid importer."""
from nodebpy import geometry as g
from nodebpy.builder import CustomGeometryGroup


class PackedVolume(CustomGeometryGroup):
    _name = "Unpack Microscopy Volume"

    def __init__(self, holder, vertex_offset, size, grid_name):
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
    bundle = g.GetGeometryBundle(geometry=g.ObjectInfo(object=holder).o.geometry)
    volume_data = g.SeparateBundle(bundle=bundle.o.bundle, define_signature=True)
    volume_data.node.bundle_items.new("GEOMETRY", "Packed Volume Data")
    vertex = g.IntegerMath.add(vertex_offset, g.IntegerMath.divide_floor(index, 3).o.value).o.value
    packed = g.SampleIndex.point.vector(
        geometry=volume_data.node.outputs["Packed Volume Data"],
        value=g.Position().o.position,
        index=vertex,
    ).o.value
    xyz = g.SeparateXYZ(vector=packed).o
    value = g.IndexSwitch.float(
        index=g.IntegerMath.modulo(index, 3).o.value, items=[xyz.x, xyz.y, xyz.z],
    ).o.output
    grid = g.FieldToGrid.float(topology=topology, items={"Data": value}).node.outputs["Data"]
    return g.StoreNamedGrid.float(name=grid_name, grid=grid).o.volume
