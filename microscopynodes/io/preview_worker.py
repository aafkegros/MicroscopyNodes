"""Standalone Dask reader. stdin carries JSON lines, stdout carries raw F-order samples."""
import json
from pathlib import Path
import sys


def main():
    # Use Blender's bundled interpreter and installed wheels without importing bpy.
    root = Path(__file__).resolve().parents[1]
    sys.path.extend([*sys.argv[1:], str(root / "io"), str(root / "file_to_array")])
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    from multiscale import BlockCache, Level, Plan, as_txyz
    from source_array import open_source_array

    levels = {}
    caches = {}
    for line in sys.stdin.buffer:
        try:
            job = json.loads(line)
            channel = job["channel"]
            name = job["name"]
            key = channel, name
            if key not in levels:
                raw = open_source_array(job["source"], job["path"])
                array = as_txyz(raw, job["axes"], channel)
                levels[key] = Level(name, array, (1.,)*3, (0.,)*3, 0)
            plan = Plan(levels[key], job["lo"], job["hi"],
                        tuple(map(tuple, job["blocks"])), 0.)
            cache = caches.setdefault(channel, BlockCache())
            for item in caches.values():
                item.trim(job["limit"])
            values = plan.read(job["frame"], cache, job["limit"], workers=4)
            output.write(b"OK\n")
            output.write(memoryview(values.T).cast("B"))
            del values
        except BrokenPipeError:
            return
        except Exception as exc:
            output.write(json.dumps(str(exc)[:1024]).encode() + b"\n")
        output.flush()


if __name__ == "__main__":
    main()
