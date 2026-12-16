"""Build the packed XYZ branch of the shared grid importer."""
from nodebpy import geometry as g


def sample_volume(holder, vertex_offset, size, origin, step, grid_name):
    topology = g.CubeGridTopology(
        resolution_x=size[0], resolution_y=size[1], resolution_z=size[2],
        bounds_min=(0., 0., 0.), bounds_max=g.CombineXYZ(*size).o.vector,
    ).o.topology
    # The holder stores X fastest, in local indices of the loaded box.
    voxel = g.VoxelIndex().o
    row = g.IntegerMath.add(voxel.y, g.IntegerMath.multiply(voxel.z, size[1]).o.value).o.value
    index = g.IntegerMath.add(voxel.x, g.IntegerMath.multiply(row, size[0]).o.value).o.value
    bundle = g.GetGeometryBundle(geometry=g.ObjectInfo(object=holder).o.geometry)
    samples = g.SeparateBundle(bundle=bundle.o.bundle, define_signature=True)
    samples.node.bundle_items.new("GEOMETRY", "Packed Samples")
    vertex = g.IntegerMath.add(vertex_offset, g.IntegerMath.divide_floor(index, 3).o.value).o.value
    packed = g.SampleIndex.point.vector(
        geometry=samples.node.outputs["Packed Samples"],
        value=g.Position().o.position,
        index=vertex,
    ).o.value
    xyz = g.SeparateXYZ(vector=packed).o
    value = g.IndexSwitch.float(
        index=g.IntegerMath.modulo(index, 3).o.value, items=[xyz.x, xyz.y, xyz.z],
    ).o.output
    grid = g.FieldToGrid.float(topology=topology, items={"Data": value}).node.outputs["Data"]
    local = g.CombineTransform(translation=origin, scale=step).o.transform
    return g.StoreNamedGrid.float(name=grid_name, grid=grid).o.volume, local
