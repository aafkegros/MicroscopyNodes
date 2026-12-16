"""Standalone Dask reader. Shared memory carries samples, stdout signals completion."""
import json
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path
import sys
import time


def worker_limit(jobs):
    """One remote channel can have enough independent chunks to fill the pool."""
    if any(job["source"].startswith(("https://", "http://", "s3://")) for job in jobs):
        return 16
    return 4


def fully_cached(jobs, caches):
    """Only the worker knows exactly which blocks survived LRU eviction."""
    for job in jobs:
        cache = caches.get(job["channel"])
        if cache is None or any(
                (job["name"], job["frame"], tuple(block)) not in cache.items
                for block in job["blocks"]):
            return False
    return True


def main():
    # Use Blender's bundled interpreter and installed wheels without importing bpy.
    root = Path(__file__).resolve().parents[1]
    sys.path.extend([*sys.argv[1:], str(root / "io"), str(root / "file_to_array")])
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import numpy as np
    from multiscale import BlockCache, Level, Plan, as_txyz, read_plans
    from source_array import open_source_array

    sources = {}
    levels = {}
    caches = {}

    def prepare(job):
        channel = job["channel"]
        name = job["name"]
        source = job["source"], job["path"]
        # Keep just one Dask graph per channel and source level. Sample
        # cache keys still include the stride, so zooming back is safe.
        key = channel, source
        if key not in levels or levels[key].name != name:
            if source not in sources:
                sources[source] = open_source_array(*source)
            array = as_txyz(sources[source], job["axes"], channel)
            stride = job.get("stride", (1, 1, 1))
            array = array[:, ::stride[0], ::stride[1], ::stride[2]]
            levels[key] = Level(name, array, (1.,)*3, (0.,)*3, 0)
        plan = Plan(levels[key], job["lo"], job["hi"],
                    tuple(map(tuple, job["blocks"])), 0., job["batch_size"])
        cache = caches.setdefault(channel, BlockCache())
        return plan, job["frame"], cache, job["limit"]

    def transfer(batch, buffer):
        def cancelled():
            return buffer.buf[batch["cancel_offset"]] != 0

        jobs = batch["jobs"]
        for item in caches.values():
            item.trim(jobs[0]["limit"])
        if not fully_cached(jobs, caches):
            # The deadline starts in Blender, so IPC and startup count toward it.
            while (remaining := batch["ready_at"] - time.monotonic()) > 0:
                if cancelled():
                    return
                time.sleep(min(remaining, .005))
        # The parent allocates a fresh zeroed segment for every request.
        # Write into its channel ranges directly, keeping culled holes zero.
        offset = 0
        reads = []
        for job in jobs:
            if cancelled():
                return
            plan, frame, cache, limit = prepare(job)
            shape = tuple(b-a for a, b in zip(plan.lo, plan.hi))
            values = np.ndarray(shape, dtype="f4", buffer=buffer.buf, offset=offset, order="F")
            reads.append((plan, frame, cache, limit, values))
            offset += values.nbytes

        workers = worker_limit(jobs)
        read_plans(reads, workers=workers, cancelled=cancelled)

    for line in sys.stdin.buffer:
        try:
            batch = json.loads(line)
            buffer = SharedMemory(name=batch["buffer"], track=False)
            try:
                transfer(batch, buffer)
            finally:
                buffer.close()
            output.write(b"OK\n")
        except BrokenPipeError:
            return
        except Exception as exc:
            output.write(json.dumps(str(exc)[:1024]).encode() + b"\n")
        output.flush()


if __name__ == "__main__":
    main()
