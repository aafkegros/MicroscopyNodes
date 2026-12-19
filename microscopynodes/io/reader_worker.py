"""Standalone Dask reader. Shared memory carries samples, stdout signals completion."""
import json
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path
import sys


def worker_limit(jobs):
    """One remote channel can have enough independent chunks to fill the pool."""
    if any(job["source"].startswith(("https://", "http://", "s3://")) for job in jobs):
        return 16
    return 4


def main():
    # Use Blender's bundled interpreter and installed wheels without importing bpy.
    root = Path(__file__).resolve().parents[1]
    sys.path.extend([*sys.argv[1:], str(root / "io"), str(root / "file_to_array")])
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import numpy as np
    from multiscale import BlockCache, Level, Plan, as_txyz, read_plans
    from sources import open_source_array

    # Each registration has its own identity, even after reloading the same
    # path. Never reuse sample blocks or Dask graphs across registrations.
    datasets = {}

    def configure(limits):
        for dataset in list(datasets):
            if str(dataset) not in limits:
                del datasets[dataset]
                continue
            # Culled channels give their cache space back to the active ones.
            for channel, cache in datasets[dataset][2].items():
                cache.trim(limits[str(dataset)].get(str(channel), 0))

    def prepare(job, sources, levels, caches):
        channel = job["channel"]
        name = job["name"]
        source = job["source"], job["path"], job["axes"]
        # Keep just one Dask graph per channel and source level. Sample
        # cache keys still include the stride, so zooming back is safe.
        key = channel, source
        if key not in levels or levels[key].name != name:
            if source not in sources:
                sources[source] = open_source_array(*source[:2], axes_order=job["axes"])
            array = as_txyz(sources[source], job["axes"], channel)
            stride = job.get("stride", (1, 1, 1))
            array = array[:, ::stride[0], ::stride[1], ::stride[2]]
            levels[key] = Level(name, array, (1.,)*3, (0.,)*3, 0)
        plan = Plan(levels[key], job["lo"], job["hi"],
                    tuple(map(tuple, job["blocks"])), job["batch_size"])
        cache = caches.setdefault(job.get("slot", channel), BlockCache())
        return plan, job["frame"], cache, job["limit"]

    def transfer(batch, buffer):
        def cancelled():
            return buffer.buf[batch["cancel_offset"]] != 0

        buffer.buf[batch["cancel_offset"] + 1] = 1
        if cancelled():
            return
        if "histogram" in batch:
            values = np.ndarray(batch["count"], dtype="f4", buffer=buffer.buf)
            bins, lower = batch["histogram"], batch["lower"]
            hist = np.histogram(values, bins=bins, range=(lower, 1.))[0]
            hist[0 if lower == 0 else bins // 2] = 0
            np.ndarray(bins, dtype="i8", buffer=buffer.buf)[:] = hist
            return
        sources, levels, caches = datasets.setdefault(batch["dataset"], ({}, {}, {}))
        jobs = batch["jobs"]
        for item in caches.values():
            item.trim(jobs[0]["limit"])
        # The parent allocates a fresh zeroed segment for every request.
        # Write into its channel ranges directly, keeping culled holes zero.
        offset = 0
        reads = []
        for job in jobs:
            if cancelled():
                return
            plan, frame, cache, limit = prepare(job, sources, levels, caches)
            shape = tuple(b-a for a, b in zip(plan.lo, plan.hi))
            values = np.ndarray(shape, dtype="f4", buffer=buffer.buf, offset=offset, order="F")
            reads.append((plan, frame, cache, limit, values))
            offset += values.nbytes

        workers = worker_limit(jobs)
        read_plans(reads, workers=workers, cancelled=cancelled, ready_at=batch["ready_at"])

    for line in sys.stdin.buffer:
        try:
            batch = json.loads(line)
            if "limits" in batch:
                configure(batch["limits"])
                continue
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
