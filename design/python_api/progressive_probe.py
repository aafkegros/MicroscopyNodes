"""Run once per mode in standalone bpy. Reads the public Dino pyramid over HTTPS."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
from time import perf_counter as clock, sleep
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import microscopynodes as micn
from microscopynodes.importing import pipeline
from microscopynodes.streaming import dataset, handlers
from microscopynodes.ui.preferences import addon_preferences

URL = "https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr"


def rss(pid):
    # ps reports KiB on macOS and Linux. Process RSS includes shared mappings.
    value = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)])
    return int(value) / 1024


def probe(mode):
    prefs = addon_preferences()
    prefs.ram_view, prefs.ram_loading, prefs.ram_limit_mib = "NONE", mode, 128
    start = clock()
    model = micn.DatasetModel.from_file(URL, volume=False, surface=False, labelmask=False)
    model.channels = model.channels[:2]
    model.channels[0].viz.volume = True
    model.channels[1].viz.labelmask = True
    model.channels[1].viz.mesher = "openvdb"
    request = pipeline.build_request(model)
    print("metadata seconds", round(clock()-start, 3))
    pack = dataset.pack_samples
    samples = []
    stop = threading.Event()
    base = rss(os.getpid())

    def monitor():
        while not stop.wait(.05):
            process = handlers.pool.reader.process
            if process and process.poll() is None:
                samples.append((rss(os.getpid()) - base, rss(process.pid)))

    def measure(holder, channels, offline):
        t = clock()
        pack(holder, channels, offline)
        print("packed", [c.key[1] for c in channels], "at", round(clock()-load, 3),
              "write ms", round((clock()-t)*1000, 1), "verts", len(holder.data.vertices))

    # Use modal planning with real Blender data, manually ticking the event loop.
    class UI:
        def __getattr__(self, attr):
            return getattr(bpy, attr)

        class app:
            background = False

            def __getattr__(self, attr):
                return getattr(bpy.app, attr)

        app = app()

    thread = threading.Thread(target=monitor)
    thread.start()
    try:
        with patch.object(pipeline, "bpy", UI()), patch.object(dataset, "bpy", UI()), \
                patch.object(handlers, "bpy", UI()), patch.object(handlers, "_ensure_timer", lambda: None), \
                patch.object(dataset, "pack_samples", measure):
            load = clock()
            job = pipeline.prepare_data(request, modal=True)
            stream = job.stream
            try:
                while not job.poll(bpy.context):
                    if clock()-load > 180:
                        raise TimeoutError("first delivery")
                    sleep(.02)
                pipeline.apply_import(job)
            finally:
                job.close()
            bpy.context.view_layer.update()
            print("first seconds", round(clock()-load, 3))
            target = None
            while True:
                handlers._poll()
                bpy.context.view_layer.update()
                if any(c.error for c in stream.channels):
                    raise RuntimeError([c.error for c in stream.channels])
                if not any(c.preview or c.pending for c in stream.channels):
                    target = target or clock()
                    if not any(c.refine is not None for c in stream.channels):
                        break
                if clock()-load > 300:
                    raise TimeoutError("refinement")
                sleep(.01)
            assert [c.key[1] for c in stream.channels] == ["s2", "s2"]
            print("target seconds", round(target-load, 3), "incl histogram", round(clock()-load, 3))
    finally:
        stop.set()
        thread.join()
        if samples:
            print("MiB baseline, peak host delta, peak reader, peak simultaneous sum above baseline",
                  *[round(x, 1) for x in (base, *map(max, zip(*samples)), max(map(sum, samples)))])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["PROGRESSIVE", "SINGLE"])
    args = parser.parse_args()
    micn._test_register()
    try:
        bpy.context.preferences.system.use_online_access = True
        probe(args.mode)
    finally:
        handlers.stop_streams()
        micn.unregister()
