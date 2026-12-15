"""Build the sample-mesh branch of the shared grid importer."""
from nodebpy import geometry as g


def sample_volume(samples, size, origin, step, grid_name):
    topology = g.CubeGridTopology(
        resolution_x=size[0], resolution_y=size[1], resolution_z=size[2],
        bounds_min=(0., 0., 0.), bounds_max=g.CombineXYZ(*size).o.vector,
    ).o.topology
    # The sample mesh stores X fastest, in local indices of the loaded box.
    voxel = g.VoxelIndex().o
    row = g.IntegerMath.add(voxel.y, g.IntegerMath.multiply(voxel.z, size[1]).o.value).o.value
    index = g.IntegerMath.add(voxel.x, g.IntegerMath.multiply(row, size[0]).o.value).o.value
    value = g.SampleIndex.point.float(
        geometry=g.ObjectInfo(object=samples).o.geometry,
        value=g.NamedAttribute.float(name="intensity").o.attribute,
        index=index,
    ).o.value
    grid = g.FieldToGrid.float(topology=topology, items={"Data": value}).node.outputs["Data"]
    local = g.CombineTransform(translation=origin, scale=step).o.transform
    return g.StoreNamedGrid.float(name=grid_name, grid=grid).o.volume, local
