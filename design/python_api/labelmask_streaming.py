"""Measure the actual RAM reader in fresh standalone bpy processes, one case at a time."""
from collections import Counter
import csv
import json
import math
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
from time import perf_counter as clock

SCRIPT = Path(__file__).resolve()
MIB = 1 << 20
stats = Counter()


def peak():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (MIB if sys.platform == "darwin" else 1024)


def timed(fn, key):
    def call(*args, **kwargs):
        start = clock()
        try:
            return fn(*args, **kwargs)
        finally:
            stats[key] += 1000 * (clock() - start)
    return call


def worker():
    sys.argv = sys.argv[2:]
    here = Path(sys.argv[0]).parent
    sys.path.extend([*sys.argv[1:], str(here), str(here.parent / "io")])
    import reader_worker
    import multiscale
    import mesher
    import openvdb
    import zmesh

    class Proxy:
        def __init__(self, instance):
            self.instance = instance

        def __getattr__(self, name):
            fn = getattr(self.instance, name)
            if name in ("copyFromArray", "mesh"):
                return timed(fn, "native_ms")
            if name in ("convertToQuads", "convertToPolygons", "get"):
                return timed(fn, "extract_ms")
            return fn

    grid, mesh = openvdb.FloatGrid, zmesh.Mesher
    openvdb.FloatGrid = lambda: Proxy(grid())
    zmesh.Mesher = lambda *a: Proxy(mesh(*a))
    multiscale.read_plans = timed(multiscale.read_plans, "decode_ms")
    mesher.LabelMesher.mesh = timed(mesher.LabelMesher.mesh, "mesh_ms")
    stats["reader_base"] = peak()
    stdout = sys.stdout

    class Trace:
        def write(self, data):
            stats["reader_peak"] = peak()
            Path(os.environ["TRACE"]).write_text(json.dumps(stats))
            return stdout.buffer.write(data)

        def flush(self):
            stdout.buffer.flush()

    from types import SimpleNamespace
    sys.stdout = SimpleNamespace(buffer=Trace())
    reader_worker.main()


def prepare(folder):
    import numpy as np
    import zarr
    from labelmask_zmesh import URL, fetch

    if not all((folder / f"s{i}.npy").exists() for i in range(1, 5)):
        fetch(folder)
    if not (folder / "em.npy").exists():
        from ssl import create_default_context
        opts = {"ssl": create_default_context(cafile="/etc/ssl/cert.pem")} if sys.platform == "darwin" else {}
        np.save(folder / "em.npy", zarr.open_group(URL, mode="r", storage_options=opts)["s3"][0])
    for name in ("s1", "s2", "s3", "s4", "checker"):
        path = folder / (name + ".zarr")
        if path.exists():
            continue
        group = zarr.open_group(path, mode="w", zarr_format=2)
        checker = name == "checker"
        data = ((np.indices((96,)*3).sum(0)[None] % 2 + 1).astype("u1") if checker else
                np.load(folder / f"{name}.npy", mmap_mode="r"))
        level = "s0" if checker else name
        a = group.create_array(level, shape=(1+len(data), *data.shape[1:]), dtype=data.dtype,
                               chunks=(1, 32, 64, 64))
        a[1:] = data
        if name == "s3":
            a[0] = np.load(folder / "em.npy")
        axes = [dict(name="c", type="channel"),
                *(dict(name=i, type="space", unit="micrometer") for i in "zyx")]
        spacing = .02 * 2**int(level[1])
        group.attrs["multiscales"] = [dict(version="0.4", axes=axes, datasets=[
            dict(path=level, coordinateTransformations=[dict(type="scale", scale=[1, *([spacing]*3)])])])]


def pan(stream, obj, node):
    """Sweep a narrow clip volume across the s1 crop, then await the final view."""
    from mathutils import Matrix
    from time import sleep
    from microscopynodes.nodes.geometry import affine
    from microscopynodes.streaming import viewport
    from microscopynodes.ui.preferences import addon_preferences

    addon_preferences().ram_view = "AUTO"
    world = obj.object.matrix_world @ Matrix(affine.read(node))
    viewport._viewport_projection = lambda window: projection
    refresh = []
    start = clock()

    def tick():
        t = clock()
        done = stream.refresh(interactive=True)
        refresh.append(1000 * (clock() - t))
        assert clock() - start < 30
        return done

    for center in range(24, 235, 10):
        projection = Matrix.Diagonal((1/21, 1/85, 1/85, 1)) @ Matrix.Translation((-center, -128, -128)) @ world.inverted()
        tick()
        sleep(.015)
    last = clock()
    while not tick():
        sleep(.005)
    c, = stream.channels
    assert not c.error and c.key[4][0] == 192 and c.key[5][0] == 256, c.key[4:6]
    assert node.inputs["Grid Origin"].default_value[0] == 192
    return dict(max_tick_ms=round(max(refresh), 2), settle_ms=round(1000*(clock()-last), 2))


def case(folder, name, channels, backend):
    sys.path.insert(0, str(SCRIPT.parents[2]))
    import bpy
    import zarr
    import microscopynodes as m
    from microscopynodes.streaming import handlers, label_meshes
    from microscopynodes.streaming.reader_process import ReaderProcess
    from microscopynodes.ui.preferences import addon_preferences
    m._test_register()
    bpy.utils.expose_bundled_modules()
    launch = subprocess.Popen

    def instrument(cmd, *args, **kwargs):
        if isinstance(cmd, list) and len(cmd) >= 3 and str(cmd[2]).endswith("reader_worker.py"):
            cmd = [*cmd[:2], str(SCRIPT), "worker", *cmd[2:]]
        return launch(cmd, *args, **kwargs)

    subprocess.Popen = instrument
    reply = ReaderProcess._mesh_reply

    def transfer(reader, msg):
        if msg["state"] == "offer":
            reader.start_copy = clock()
        result = reply(reader, msg)
        if msg["state"] == "done":
            stats["transfer_ms"] += 1000 * (clock() - reader.start_copy)
            stats["payload_mib"] += reader.mesh.layout.size / MIB
        return result

    ReaderProcess._mesh_reply = transfer
    label_meshes._build_mesh = timed(label_meshes._build_mesh, "write_ms")
    path = Path(folder) / ("s1.zarr" if name == "pan" else name + ".zarr")
    a = zarr.open_group(path, mode="r")["s0" if name == "checker" else "s1" if name == "pan" else name]
    prefs = addon_preferences()
    prefs.ram_view = "NONE"
    prefs.ram_limit_mib = math.ceil(math.prod(a.shape[1:])*a.dtype.itemsize*len(channels)/MIB)
    try:
        stats["host_base"] = peak()
        start = clock()
        ds = m.Dataset()
        with ds.multichannel("Sample") as obj:
            for c in channels:
                if c == "0":
                    grid = obj.import_grid(path, channel=0, name="EM")
                    obj.add_channel("EM", grid=grid.o.grid)
                else:
                    node = obj.import_labelmask(path, channel=int(c), mesher=backend, name="Mask"+c)
                    obj.add_channel("Mask"+c, mesh=node.o.geometry)
        stats["load_ms"] = 1000 * (clock()-start)
        stream = handlers.stream_for_holder(ds.holder.object)
        assert all(c.key and not c.error for c in stream.channels)
        extra = pan(stream, obj, node.node) if name == "pan" else {}
        start = clock()
        obj.node_tree.update_tag()
        obj.object.update_tag()
        bpy.context.view_layer.update()
        obj.object.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
        stats["eval_ms"] = 1000 * (clock()-start)
        stats["host_peak"] = peak()
        stats.update(json.loads(Path(os.environ["TRACE"]).read_text()))
        stats["prep_ms"] = stats["mesh_ms"] - stats["native_ms"] - stats["extract_ms"]
        row = dict(region=name, channels="+".join(channels), backend=backend, budget=prefs.ram_limit_mib,
                   chosen=";".join(c.scale_label for c in stream.channels))
        for key in ("decode_ms native_ms extract_ms prep_ms transfer_ms write_ms eval_ms load_ms "
                    "payload_mib reader_base reader_peak host_base host_peak").split():
            row[key] = round(stats[key], 2)
        row.update(extra)
        Path(os.environ["RESULT"]).write_text(json.dumps(row))
    finally:
        handlers.stop_streams()
        m.unregister()


def run(folder, dest, *, pan_only=False):
    prepare(folder)
    if pan_only:
        cases = [("pan", "1")]
    else:
        cases = [(level, str(i)) for level in ("s4", "s3", "s2", "s1") for i in range(1, 7)]
        cases += [("s3", "0146"), ("s3", "123456"), ("checker", "1")]
    for name, channels in cases:
        for backend in ("openvdb", "zmesh"):
            with tempfile.TemporaryDirectory() as tmp:
                result = Path(tmp) / "row"
                subprocess.run([sys.executable, str(SCRIPT), "case", folder, name, channels, backend],
                               env=dict(os.environ, RESULT=str(result), TRACE=tmp+"/trace", BLENDER_USER_RESOURCES=tmp),
                               check=True, timeout=180)
                row = json.loads(result.read_text())
                print(row, flush=True)
                with dest.open("a", newline="") as output:
                    writer = csv.DictWriter(output, row, lineterminator="\n")
                    if not output.tell():
                        writer.writeheader()
                    writer.writerow(row)


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker()
    elif sys.argv[1] == "case":
        case(*sys.argv[2:])
    else:
        run(Path(sys.argv[1]), Path(sys.argv[2]), pan_only="--pan" in sys.argv)
