"""Isolated OME-Zarr crop benchmark. Each measurement runs in a fresh bpy process."""
import argparse
from pathlib import Path
import resource
from statistics import median
import subprocess
import sys
from time import perf_counter

import numpy as np

URL = "https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr"
# ZYX start and side in voxels. s1 and s2 cover the same physical region.
CROPS = {"s0": (384, 704, 704, 128), "s1": (96, 256, 256, 256), "s2": (48, 128, 128, 128)}
LEVELS = (*CROPS, "s3", "s4")
HEADER = ("level", "channel", "method", "labels", "faces", "prep_ms", "write_ms", "eval_ms",
          "total_ms", "baseline_mib", "peak_mib", "increase_mib")


def fetch(folder):
    import ssl
    import zarr

    opts = {}
    if sys.platform == "darwin":
        opts["storage_options"] = {"ssl": ssl.create_default_context(cafile="/etc/ssl/cert.pem")}
    group = zarr.open_group(URL, mode="r", **opts)
    folder.mkdir(parents=True, exist_ok=True)
    for level in LEVELS:
        dest = folder / f"{level}.npy"
        if dest.exists():
            continue
        array = group[level]
        if level not in CROPS:
            np.save(dest, array[1:7].astype("u2"))
            continue
        z, y, x, n = CROPS[level]
        data = np.empty((6, n, n, n), dtype="u2")
        for i in range(0, n, 16):
            data[:, i:i+16] = array[1:7, z+i:z+i+16, y:y+n, x:x+n]
        np.save(dest, data)


def prepare_triangles(data):
    import zmesh

    mesher = zmesh.Mesher((1, 1, 1))
    mesher.mesh(data.T, close=True)
    vertices, triangles, owners = [], [], []
    offset = 0
    for oid in mesher.ids():
        part = mesher.get(oid, normals=False, reduction_factor=0, voxel_centered=False)
        vertices.append(part.vertices)
        part.faces += offset
        triangles.append(part.faces.view("i4"))
        owners.append(np.full(len(part.vertices), oid, "i4"))
        offset += len(part.vertices)
        mesher.erase(oid)
    if not vertices:
        return np.empty((0, 3), "f4"), np.empty((0, 3), "i4"), np.empty(0, "i4")
    coords = np.concatenate(vertices)
    coords -= 1  # Remove close=True padding, as in the cached label importer.
    return coords, np.concatenate(triangles), np.concatenate(owners)


def put_triangles(mesh, coords, triangles, owners):
    mesh.clear_geometry()
    if len(coords):
        mesh.vertices.add(len(coords))
        mesh.attributes["position"].data.foreach_set("vector", coords.ravel())
        mesh.loops.add(triangles.size)
        mesh.polygons.add(len(triangles))
        mesh.polygons.foreach_set("loop_start", np.arange(0, triangles.size, 3, dtype="i4"))
        mesh.attributes[".corner_vert"].data.foreach_set("value", triangles.ravel())
        attr = mesh.attributes.get("oid") or mesh.attributes.new("oid", "INT", "POINT")
        attr.data.foreach_set("value", owners)
    mesh.update(calc_edges=True)


def setup(method, shape):
    import bpy
    from labelmask_gn import BoxLabelsToMesh, TreeBuilder, g, synthetic_grid

    def empty(name):
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        bpy.context.scene.collection.objects.link(obj)
        return obj

    obj = empty("Labels")
    source = empty("Voxels") if method != "zmesh" else None
    with TreeBuilder.geometry("Label evaluation", arrange=None) as tree:
        geometry = tree.inputs.geometry("Geometry")
        if source is not None:
            grid = synthetic_grid(source, shape, (1., 1., 1.), packed=method == "packed")
            instances = BoxLabelsToMesh(grid, geometry).o.instances
        else:
            oid = g.NamedAttribute.integer(name="oid").o.attribute
            split = g.SplitToInstances.point(geometry=geometry, group_id=oid)
            instances = g.StoreNamedAttribute.instance.integer(
                geometry=split.o.instances, name="oid", value=split.o.group_id,
            ).o.geometry
        instances >> tree.outputs.geometry("Instances")
    obj.modifiers.new("Labels", "NODES").node_group = tree.tree
    return obj, source


def update(data, obj, source, method):
    import bpy
    from labelmask_gn import label_boxes, update_labels

    start = perf_counter()
    if source is None:
        payload = prepare_triangles(data)
        prepared = perf_counter()
        put_triangles(obj.data, *payload)
        del payload
    else:
        samples = data.astype("f4")
        ids, boxes = label_boxes(samples)
        prepared = perf_counter()
        if method == "packed":
            xyz = np.zeros(3 * ((samples.size + 2) // 3), dtype="f4")
            xyz[:samples.size] = samples.ravel()
            if not source.data.vertices:
                source.data.vertices.add(xyz.size // 3)
            source.data.attributes["position"].data.foreach_set("vector", xyz)
            del xyz
        else:
            if not source.data.vertices:
                source.data.vertices.add(samples.size)
                source.data.attributes.new("sample", "FLOAT", "POINT")
            source.data.attributes["sample"].data.foreach_set("value", samples.ravel())
        source.data.update()
        if len(obj.data.vertices) != len(ids):
            obj.data.clear_geometry()
            obj.data.vertices.add(len(ids))
        if "oid" not in obj.data.attributes:
            obj.data.attributes.new("oid", "INT", "POINT")
        update_labels(obj, ids, boxes)
        del samples, boxes
    written = perf_counter()
    bpy.context.view_layer.update()
    result = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
    end = perf_counter()
    return np.array([prepared - start, written - prepared, end - written, end - start]) * 1000, result


def peak():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)


def measure(folder, level, channel, method, repeats):
    import bpy
    import zmesh  # Load the same dependencies in both processes before the baseline.
    from labelmask_gn import label_boxes, read_ids

    # Drop the mapping after copying just this channel. Do not retain all six.
    data = np.load(folder / f"{level}.npy", mmap_mode="r")[channel-1].copy()
    mirrored = data[:, :, ::-1].copy()
    obj, source = setup(method, data.shape)
    baseline = peak()
    samples, id_samples = [], []
    for step in range(repeats + 1):
        values = mirrored if step % 2 else data
        timing, result = update(values, obj, source, method)
        samples.append(timing)
        cloud = result.instances_pointcloud()
        if cloud and len(cloud.points):
            ids = np.sort(read_ids(cloud))
        else:
            ids = np.empty(0, "i4")
        id_samples.append(ids)
        del cloud, result
    high = peak()
    expected, (lower, size) = label_boxes(values)
    for ids in id_samples:
        np.testing.assert_array_equal(ids, expected)
    # Realize and inspect only after the memory and time measurements.
    from labelmask_gn import TreeBuilder, evaluate, g
    with TreeBuilder.geometry("Audit instances", arrange=None) as tree:
        instances = tree.inputs.geometry("Instances")
        markers = g.InstancesToPoints(instances=instances).o.points
        mesh = g.RealizeInstances(instances).o.geometry
        g.JoinGeometry([markers, mesh]).o.geometry >> tree.outputs.geometry("Geometry")
    obj.modifiers.new("Audit", "NODES").node_group = tree.tree
    _, faces, bounds = evaluate(obj, expected)
    if len(expected):
        target = np.stack([lower + .5, lower + size - 1.5], axis=1)
        np.testing.assert_allclose(bounds, target, atol=.51)
    timings = [median(column) for column in zip(*samples[1:])]
    print(",".join(map(str, (level, channel, method, len(ids), faces,
                              *[round(v, 2) for v in (*timings, baseline, high, high-baseline)]))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--case", nargs=3, metavar=("LEVEL", "CHANNEL", "METHOD"))
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.fetch:
        fetch(args.folder)
    elif args.case:
        level, channel, method = args.case
        if level not in LEVELS or channel not in tuple("123456") or method not in ("box", "packed", "zmesh"):
            parser.error("Expected s0 through s4, a label channel from 1 to 6, and box/packed/zmesh")
        measure(args.folder, level, int(channel), method, args.repeats)
    else:
        print(",".join(HEADER), flush=True)
        for level in LEVELS:
            for channel in range(1, 7):
                methods = ("box", "packed", "zmesh") if level in CROPS else ("packed", "zmesh")
                for method in methods:
                    subprocess.run([sys.executable, __file__, str(args.folder), "--case", level, str(channel),
                                    method, "--repeats", str(args.repeats)], check=True)
