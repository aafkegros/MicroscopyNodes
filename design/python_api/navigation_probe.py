"""Standalone bpy pan experiment. No production timer or user scene changes."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from time import perf_counter as clock, sleep
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT = Path(__file__).resolve()


def worker():
    """Count actual chunk fetches, including work in cancelled reads."""
    report, script, *paths = sys.argv[2:]
    sys.argv = [script, *paths]
    here = Path(script).parent
    sys.path.extend([*paths, str(here), str(here.parent / "io")])
    import reader_worker
    import multiscale
    from mesher import LabelMesher
    from readers.remote import RemoteStore
    from zarr.storage import LocalStore

    log = open(report, "a", buffering=1)
    count = 0

    def counted(get):
        async def fetch(store, key, *args, **kwargs):
            nonlocal count
            result = await get(store, key, *args, **kwargs)
            if result is not None and key.split("/")[-1].replace(".", "").isdigit():
                count += 1
            return result
        return fetch

    for store in (LocalStore, RemoteStore):
        store.get = counted(store.get)
    read = multiscale.read_plans
    mesh = LabelMesher.mesh

    def reads(*args, **kwargs):
        before = count
        done = read(*args, **kwargs)
        print("read" if done else "cancel", count-before, file=log)
        return done

    def meshes(*args, **kwargs):
        try:
            return mesh(*args, **kwargs)
        finally:
            print("mesh", 1, file=log)

    multiscale.read_plans = reads
    LabelMesher.mesh = meshes
    reader_worker.main()


def local_pyramid(folder):
    import numpy as np
    import zarr
    path = folder / "pan.zarr"
    group = zarr.open_group(path, mode="w", zarr_format=2)
    datasets = []
    for i in range(3):
        step = 2**i
        z, y, x = np.ogrid[:128:step, :160:step, :832:step]
        signal = (x+y+z) % 256
        labels = ((x%64-32)**2 + (y-80)**2 + (z-64)**2 < 27**2) * (1+x//64)
        group.create_array(f"s{i}", data=np.array([signal, labels], dtype="u2"), chunks=(1, 32, 64, 64))
        datasets.append(dict(path=f"s{i}", coordinateTransformations=[
            dict(type="scale", scale=[1, step, step, step])]))
    axes = [dict(name="c", type="channel"),
            *(dict(name=a, type="space", unit="micrometer") for a in "zyx")]
    group.attrs["multiscales"] = [dict(version="0.4", axes=axes, datasets=datasets)]
    return path


def run(args, folder):
    import bpy
    from mathutils import Matrix
    from progressive_probe import URL, rss, micn, handlers, addon_preferences
    from microscopynodes.nodes.geometry import affine
    from microscopynodes.streaming import dataset, reader_process, viewport
    from microscopynodes.streaming.multiscale import plan_view, plan_preview

    report = folder / "reads.log"

    def launch(cmd, **kwargs):
        return subprocess.Popen([*cmd[:2], str(SCRIPT), "worker", str(report), *cmd[2:]], **kwargs)

    reader_process.subprocess = SimpleNamespace(Popen=launch, PIPE=subprocess.PIPE)
    prefs = addon_preferences()
    prefs.ram_view, prefs.ram_limit_mib = "NONE", 2
    prefs.ram_loading = "PROGRESSIVE" if args.policy == "progressive" else "SINGLE"
    if args.remote:
        bpy.context.preferences.system.use_online_access = True
    model = micn.DatasetModel.from_file(URL if args.remote else local_pyramid(folder),
                                       volume=False, surface=False, labelmask=False)
    model.channels = model.channels[:2]
    model.channels[0].viz.volume = True
    model.channels[1].viz.labelmask = True
    model.channels[1].viz.mesher = "openvdb"
    ds = micn.Dataset(model)
    stream = handlers.stream_for_holder(ds.holder.object)
    grid, mask = stream.channels
    bpy.context.view_layer.update()
    world = ds.volume.object.matrix_world @ Matrix(affine.read(grid.nodes[0]))
    prefs.ram_view, prefs.ram_limit_mib = "AUTO", 24 if args.remote else 32
    start, end, y, z = (225, 1250, 710, 460) if args.remote else (160, 670, 80, 64)
    half = (144, 132, 110) if args.remote else (139, 90, 77)

    def clip(x):
        return (Matrix.Diagonal((*[1/r for r in half], 1)) @
                Matrix.Translation((-x, -y, -z)) @ world.inverted())

    projection = clip(start)
    viewport._viewport_projection = lambda _: projection
    stream.refresh(interactive=False)
    bpy.context.view_layer.update()
    assert grid.key and mask.key and not grid.error and not mask.error
    baseline = len(report.read_text().splitlines())
    overview_pending = False
    resident = grid.key
    commits = []
    pack = dataset.pack_samples
    select = dataset.ChannelStream._select

    def measured(holder, channels, offline):
        nonlocal resident, overview_pending
        overview_pending = False
        pack(holder, channels, offline)
        assert grid.key[:3] == mask.key[:3]
        resident = grid.key
        commits.append(resident[1])

    def covers(view):
        level = next(l for l in grid.levels if l.name == resident[1])
        visible = plan_view([level], view, sys.maxsize)
        return visible is not None and set(visible.blocks).issubset(resident[2])

    def choose(channel, mode, view, budget):
        nonlocal overview_pending
        target = select(channel, mode, view, budget)
        if moving and args.policy in ("preview", "finish"):
            # Use a wide stable overview so the crop doesn't churn at every step.
            overview = plan_preview(channel.levels, None, budget, target=target)
            assert overview is not None, "Pan requires a cheap overview at every step"
            overview_pending = True
            return overview
        return target

    pid = stream.reader.process.pid
    base = rss(os.getpid()) + rss(pid)
    memory = [base]
    stop = threading.Event()

    def sample():
        while not stop.wait(.04):
            memory.append(rss(os.getpid()) + rss(pid))

    thread = threading.Thread(target=sample)
    thread.start()
    ticks, coverage = [], []
    try:
        with patch.object(dataset, "pack_samples", measured), patch.object(dataset.ChannelStream, "_select", choose):
            began = clock()
            last = began
            moving = False
            previous = -1
            while True:
                t = clock()
                index = min(int((t-began)/args.interval), args.steps)
                if index != previous:
                    previous, last = index, t
                    projection = clip(start + (end-start)*index/args.steps)
                if t-began > 120:
                    raise TimeoutError("navigation")
                was_moving = moving
                moving = args.policy not in ("current", "progressive") and t-last < .15
                # Finish an already requested overview even if the user has stopped.
                if args.policy == "finish" and overview_pending:
                    moving = True
                stream.prepare_view()
                if moving and (args.policy == "hold" or covers(grid.view)):
                    done = False
                else:
                    if was_moving and not moving:
                        for c in stream.channels:
                            c.last_view = None
                    done = stream.refresh(interactive=True, budget=stream.last_budget)
                    bpy.context.view_layer.update()
                assert not grid.error and not mask.error, (grid.error, mask.error)
                ticks.append(clock()-t)
                coverage.append((clock(), covers(grid.view)))
                if index == args.steps and not moving and done:
                    break
                sleep(.01)
    finally:
        stop.set()
        thread.join()
    assert coverage[-1][1]
    for c in stream.channels:
        target = select(c, c.mode, c.view, stream.last_budget)
        assert (target.level.name, target.blocks) == c.key[1:3]
    counts = dict(read=0, cancel=0, mesh=0)
    for line in report.read_text().splitlines()[baseline:]:
        kind, n = line.split()
        counts[kind] += int(n)
    first = next(t for t, covered in coverage if t >= last and covered)
    uncovered = sum(b-a for (a, ok), (b, _) in zip(coverage, coverage[1:]) if not ok)
    print(json.dumps(dict(policy=args.policy, chunks=counts["read"]+counts["cancel"],
                          cancelled_chunks=counts["cancel"], meshes=counts["mesh"],
                          commits=commits, uncovered_ms=round(uncovered*1000),
                          first_ms=round((first-last)*1000), target_ms=round((coverage[-1][0]-last)*1000),
                          peak_delta_mib=round(max(memory)-base), max_tick_ms=round(max(ticks)*1000))))


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        worker()
        sys.exit()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", choices=("progressive", "current", "hold", "preview", "finish"))
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--interval", type=float, default=.06)
    parser.add_argument("--steps", type=int, default=20)
    options = parser.parse_args()
    from progressive_probe import micn, handlers
    micn._test_register()
    try:
        with tempfile.TemporaryDirectory() as path:
            run(options, Path(path))
    finally:
        handlers.stop_streams()
        micn.unregister()
