"""Standalone bpy experiment. Run in a fresh Python process, outside the extension."""
import argparse
from itertools import product
from statistics import median
from time import perf_counter

import bpy
import numpy as np
from nodebpy import TreeBuilder, geometry as g
from nodebpy.builder import CustomGeometryGroup


class LabelsToMesh(CustomGeometryGroup):
    """One instance per point's oid, including disconnected parts of the same ID."""

    _name = "Prototype Labels to Mesh"

    def __init__(self, grid, labels):
        super().__init__(Grid=grid, Labels=labels)

    def mask(self, grid, loop, oid):
        return g.Math.compare(grid, oid, 0.25).o.value

    def _build_group(self, tree):
        grid = tree.inputs.float("Grid", hide_value=True, structure_type="GRID")
        labels = tree.inputs.geometry("Labels")
        loop = g.ForEachGeometryElementZone.point(geometry=labels)
        oid = loop.items.integer(g.NamedAttribute.integer(name="oid").o.attribute, name="ID").output
        mask = self.mask(grid, loop, oid)
        mesh = g.GridToMesh(grid=mask, threshold=0.5).o.mesh
        instance = g.GeometryToInstance(mesh).o.instances
        tagged = g.StoreNamedAttribute.instance.integer(geometry=instance, name="oid", value=oid)
        loop.generated_items.geometry(tagged.o.geometry, name="Label").output >> tree.outputs.geometry("Instances")


class BoxLabelsToMesh(LabelsToMesh):
    """Sample a padded local topology in the source grid's integer index space."""

    _name = "Prototype Box Labels to Mesh"

    def mask(self, grid, loop, oid):
        def vector(name):
            field = g.NamedAttribute.vector(name=name).o.attribute
            return loop.items.vector(field, name=name).output

        lower, size = vector("lower"), vector("size")
        lo, dims = g.SeparateXYZ(lower).o, g.SeparateXYZ(size).o
        topology = g.CubeGridTopology(
            min_x=lo.x, min_y=lo.y, min_z=lo.z, bounds_min=lower, bounds_max=lower + size,
            resolution_x=dims.x, resolution_y=dims.y, resolution_z=dims.z,
        ).o.topology
        voxel = g.VoxelIndex().o
        sample = g.SampleGridIndex.float(grid=grid, x=voxel.x, y=voxel.y, z=voxel.z).o.value
        mask = g.Math.compare(sample, oid, 0.25).o.value
        local = g.FieldToGrid.float(topology=topology, items={"Mask": mask}).node.outputs["Mask"]
        return g.SetGridTransform.float(grid=local, transform=g.GridInfo.float(grid).o.transform).o.grid


def points(name, values, attribute, kind):
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(values.size)
    data = mesh.attributes.new(attribute, kind, "POINT")
    data.data.foreach_set("value", values)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def synthetic_grid(source, shape, spacing, *, packed=False):
    # Optional XYZ triples reproduce the unpacking math without a stream or holder.
    nz, ny, nx = shape
    voxels = g.ObjectInfo(object=source).o.geometry
    voxel = g.VoxelIndex().o
    row = g.IntegerMath.add(voxel.y, g.IntegerMath.multiply(voxel.z, ny).o.value).o.value
    index = g.IntegerMath.add(voxel.x, g.IntegerMath.multiply(row, nx).o.value).o.value
    if packed:
        coords = g.SampleIndex.point.vector(
            geometry=voxels, value=g.Position().o.position,
            index=g.IntegerMath.divide_floor(index, 3).o.value,
        ).o.value
        xyz = g.SeparateXYZ(coords).o
        value = g.IndexSwitch.float(
            index=g.IntegerMath.modulo(index, 3).o.value, items=[xyz.x, xyz.y, xyz.z],
        ).o.output
    else:
        value = g.SampleIndex.point.float(
            geometry=voxels, value=g.NamedAttribute.float(name="sample").o.attribute, index=index,
        ).o.value
    topology = g.CubeGridTopology(
        resolution_x=nx, resolution_y=ny, resolution_z=nz, bounds_min=(0.,)*3, bounds_max=(nx, ny, nz),
    ).o.topology
    grid = g.FieldToGrid.float(topology=topology, items={"ID": value}).node.outputs["ID"]
    transform = g.CombineTransform(scale=spacing).o.transform
    return g.SetGridTransform.float(grid=grid, transform=transform).o.grid


def update_labels(obj, ids, boxes):
    mesh = obj.data
    mesh.attributes["oid"].data.foreach_set("value", ids)
    if boxes is not None:
        for name, values in zip(("lower", "size"), boxes):
            attr = mesh.attributes.get(name) or mesh.attributes.new(name, "FLOAT_VECTOR", "POINT")
            attr.data.foreach_set("vector", values.ravel())
    mesh.update()


def build(data, ids, spacing, boxes=None):
    source = points("Voxels", data.ravel(), "sample", "FLOAT")
    obj = points("Labels", ids, "oid", "INT")
    update_labels(obj, ids, boxes)
    group = LabelsToMesh if boxes is None else BoxLabelsToMesh
    with TreeBuilder.geometry("Label evaluation", arrange=None) as tree:
        labels = tree.inputs.geometry("Labels")
        grid = synthetic_grid(source, data.shape, spacing)
        instances = group(grid, labels).o.instances
        # Audit both the original instance count/IDs and the realized geometry.
        markers = g.InstancesToPoints(instances=instances).o.points
        mesh = g.RealizeInstances(instances).o.geometry
        g.JoinGeometry([markers, mesh]).o.geometry >> tree.outputs.geometry("Geometry")
    obj.modifiers.new("Labels", "NODES").node_group = tree.tree
    return obj, source


def read_ids(geometry):
    attr = geometry.attributes["oid"]
    out = np.empty(len(attr.data), dtype="i4")
    attr.data.foreach_get("value", out)
    return out


def evaluate(obj, ids, *, audit=None):
    start = perf_counter()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    result = evaluated.evaluated_geometry()
    elapsed = (perf_counter() - start) * 1000
    mesh = result.mesh
    if not len(ids):
        assert not result.pointcloud and (not mesh or not mesh.vertices)
        return elapsed, 0, {}
    assert result.pointcloud and mesh and mesh.polygons, "Expected points and realized meshes"
    np.testing.assert_array_equal(np.sort(read_ids(result.pointcloud)), ids)
    owners = read_ids(mesh)
    found, inverse = np.unique(owners, return_inverse=True)
    np.testing.assert_array_equal(found, ids)
    coords = np.empty((len(mesh.vertices), 3), dtype="f4")
    mesh.vertices.foreach_get("co", coords.ravel())
    if audit is not None:
        # Compare actual faces independently of vertex and polygon ordering.
        audit.append(sorted((int(owners[f.vertices[0]]), sorted(tuple(coords[i]) for i in f.vertices))
                            for f in mesh.polygons))
    return elapsed, len(mesh.polygons), extrema(coords, coords, inverse, len(ids))


def extrema(starts, ends, index, count):
    bounds = np.empty((count, 2, 3), dtype="f4")
    for axis in range(3):
        bounds[:, 0, axis] = np.inf
        bounds[:, 1, axis] = -np.inf
        np.minimum.at(bounds[:, 0, axis], index, starts[:, axis])
        np.maximum.at(bounds[:, 1, axis], index, ends[:, axis])
    return bounds


def label_ids(data):
    ids = np.unique(data)
    return ids[ids != 0].astype("i4"), None


def label_boxes(data):
    """Discover IDs and bounds together, reducing X runs instead of individual voxels."""
    end = np.empty(data.shape, dtype=bool)
    np.not_equal(data[..., :-1], data[..., 1:], out=end[..., :-1])
    end[..., -1] = True
    stops = np.flatnonzero(end)
    starts = np.empty_like(stops)
    starts[0] = 0
    starts[1:] = stops[:-1] + 1
    values = data.ravel()[stops]
    keep = values != 0
    ids, index = np.unique(values[keep], return_inverse=True)

    def xyz(flat):
        return np.column_stack(np.unravel_index(flat[keep], data.shape)[::-1])

    bounds = extrema(xyz(starts), xyz(stops), index, len(ids))
    lower = bounds[:, 0] - 1
    size = bounds[:, 1] - lower + 2
    return ids.astype("i4"), (lower, size)


def check():
    data = np.zeros((16, 16, 16), dtype="f4")
    data[2:6, 2:6, 2:6] = 3
    data[2:6, 2:6, 6:10] = 70001  # touching ID
    data[9:12, 9:12, 9:12] = 3  # disconnected island
    spacing = (1., 2., 3.)
    audit, edge_audit = [], []
    for prepare in (label_ids, label_boxes):
        ids, boxes = prepare(data)
        obj, _ = build(data, ids, spacing, boxes)
        _, faces, bounds = evaluate(obj, ids, audit=audit)
        assert faces == 6 * (2 * 4**2 + 3**2)
        np.testing.assert_allclose(bounds[0], np.array([[1.5]*3, [11.5]*3]) * spacing)
        np.testing.assert_allclose(bounds[1], np.array([[5.5, 1.5, 1.5], [9.5, 5.5, 5.5]]) * spacing)
        edge = np.zeros_like(data)
        edge[:2, :3, :4] = 9
        edge[15, 15, 15] = 4
        ids, boxes = prepare(edge)
        obj, _ = build(edge, ids, spacing, boxes)
        _, faces, _ = evaluate(obj, ids, audit=edge_audit)
        assert faces == 2 * (2*3 + 2*4 + 3*4) + 6
        empty = np.zeros_like(data)
        ids, boxes = prepare(empty)
        obj, _ = build(empty, ids, spacing, boxes)
        evaluate(obj, ids)
    assert audit[0] == audit[1] and edge_audit[0] == edge_audit[1]
    print("Passed touching labels, disconnected regions, sparse IDs, anisotropic scale, edges and empty input")


def run(n, count, repeats, method, shape):
    data = np.zeros((n, n, n), dtype="f4")
    side = int(np.ceil(np.cbrt(count)))
    width = n // side
    assert width >= 4
    expected = []
    faces = 0
    for i, coord in zip(range(count), product(range(side), repeat=3)):
        block = tuple(slice(c * width + width // 4, c * width + 3 * width // 4) for c in coord)
        oid = 3 + 17 * i
        data[block] = oid
        expected.append([[s.start for s in block[::-1]], [s.stop for s in block[::-1]]])
        faces += 6 * (block[0].stop - block[0].start)**2
    expected = np.array(expected) - .5
    if shape == "scattered":
        # Eight islands per ID, with each box spanning much of the domain.
        if n % 2 or width < 8 or width % 8:
            raise ValueError("Scattered cubes require an even grid and a cell width divisible by eight")
        data = np.tile(data[::2, ::2, ::2], (2, 2, 2))
        expected = np.ceil((expected + .5) / 2) - .5
        expected[:, 1] += n // 2
        faces *= 2  # Used with even, aligned cubes.
    shifted = np.roll(data, 1, axis=2)
    prepare = label_boxes if method == "box" else label_ids
    ids, boxes = prepare(data)
    obj, source = build(data, ids, (1., 1., 1.), boxes)
    samples = []
    for step in range(repeats + 1):
        values = shifted if step % 2 else data
        start = perf_counter()
        ids, boxes = prepare(values)
        prepared = perf_counter()
        update_labels(obj, ids, boxes)
        source.data.attributes["sample"].data.foreach_set("value", values.ravel())
        source.data.update()
        written = perf_counter()
        elapsed, actual_faces, bounds = evaluate(obj, ids)
        samples.append(((prepared - start) * 1000, (written - prepared) * 1000, elapsed,
                        (written - start) * 1000 + elapsed))
        assert actual_faces == faces and len(bounds) == count
        np.testing.assert_allclose(bounds, expected + [step % 2, 0, 0])
    timings = [median(column) for column in zip(*samples[1:])]
    print(f"{shape},{method},{n},{count},{faces}," + ",".join(f"{ms:.2f}" for ms in timings), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=64)
    parser.add_argument("--labels", type=int, default=8)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--method", choices=("full", "box"), default="box")
    parser.add_argument("--shape", choices=("compact", "scattered"), default="compact")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        check()
    else:
        run(args.size, args.labels, args.repeats, args.method, args.shape)
