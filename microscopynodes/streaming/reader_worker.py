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


def _revision(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _block_keys(source, path, axes, array, registration):
    """Only share across openings when the physical data can be identified."""
    identity = (source, path, axes, array.shape, array.chunksize, array.dtype.str)
    def fallback(part):
        return identity, registration, part

    if "://" in source:
        return fallback
    local = Path(source)
    if local.is_file() and local.suffix.lower() in {".tif", ".tiff", ".mrc", ".map", ".nd2", ".ims"}:
        revision = _revision(local)
        return lambda part: (identity, revision, part)
    # A directory timestamp cannot detect an in-place chunk rewrite. For
    # ungrouped local v2 arrays validate the actual storage key as well.
    folder = local / str(path or "").lstrip("/")
    metadata = folder / ".zarray"
    if local.is_dir() and metadata.is_file():
        description = json.loads(metadata.read_text())
        chunks = tuple(description["chunks"])
        if all(all(n == size for n in axis[:-1]) and axis[-1] <= size
               for size, axis in zip(chunks, array.chunks, strict=True)):
            revision = _revision(metadata)
            separator = description.get("dimension_separator") or "."

            if separator not in (".", "/"):
                return fallback

            def key(part):
                try:
                    chunk = _revision(folder / separator.join(map(str, part)))
                except FileNotFoundError:
                    chunk = None  # An absent chunk reads as the fill value.
                return identity, revision, part, chunk

            return key
    # Remote stores, grouped/sharded arrays and compound files can be
    # shared within this opening. A new registration always reopens them.
    return fallback


def extract_labels(plan, frame, cache, cache_limit, *, backend, detail, safety=None,
                   cancelled=None, samples=None):
    """Run one admitted job in the reader, before offering a variable-sized result."""
    if __package__:
        from ..io.mesher import LabelMesher
        from ..io.mesh_safety import MeshSafety, MeshCancelled
    else:
        from mesher import LabelMesher
        from mesh_safety import MeshSafety, MeshCancelled

    limits = safety or MeshSafety()
    if cancelled and cancelled():
        raise MeshCancelled()
    shape = tuple(b - a for a, b in zip(plan.lo, plan.hi))
    if samples is None:
        samples = plan.read(frame, cache, cache_limit, labels=True, cancelled=cancelled)
        if samples is None:
            raise MeshCancelled()
    else:
        if samples.shape != shape or samples.dtype != plan.level.array.dtype:
            raise ValueError("Anonymous label samples do not match the requested crop")
    mesh = LabelMesher(backend, detail).mesh(samples, safety=limits, cancelled=cancelled)
    if cancelled and cancelled():
        raise MeshCancelled()
    limits.result(len(mesh.vertices), len(mesh.triangles), len(mesh.quads))
    return mesh


def main():
    # Use Blender's bundled interpreter and installed wheels without importing bpy.
    here = Path(__file__).resolve().parent
    sys.path.extend([*sys.argv[1:], str(here), str(here.parent / "io")])
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import numpy as np
    from multiscale import BlockCache, Level, Plan, read_plans
    from readers import open_source_array

    # Keep graphs only as long as their registration. Cache entries hold
    # immutable storage keys and decoded native blocks, never open readers.
    datasets: dict[int, dict] = {}
    cache = BlockCache()
    cache_limit = 0

    def configure(limits):
        nonlocal cache_limit
        cache_limit = sum(sum(slots.values()) for slots in limits.values())
        cache.trim(cache_limit)
        for dataset in list(datasets):
            if str(dataset) not in limits:
                del datasets[dataset]

    def prepare(job, registration):
        sources = datasets.setdefault(registration, {})
        source = job["source"], job["path"], job["axes"]
        if source not in sources:
            array = open_source_array(*source[:2], axes_order=job["axes"])
            sources[source] = array, _block_keys(*source, array, registration)
        array, key = sources[source]
        if job.get("reload"):
            # Explicit reloads bypass decoded blocks from previous source openings.
            key = lambda part: (source, registration, part)
        # Retain all original axes until a backing block has been decoded.
        level = Level(job["name"], array, (1.,)*3, (0.,)*3, 0,
                      source={"channel": job["channel"]}, axes=job["axes"],
                      stride=tuple(job.get("stride", (1, 1, 1))), block_key=key)
        if level.layout != job["layout"]:
            raise ValueError("Source chunk layout changed. Reload the dataset.")
        return Plan(level, job["lo"], job["hi"], tuple(map(tuple, job["blocks"])), job["batch_size"])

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
        jobs = batch["jobs"]
        limit = cache_limit or sum(job["limit"] for job in jobs)
        # The parent allocates a fresh zeroed segment for every request.
        # Write into its channel ranges directly, keeping culled holes zero.
        offset = 0
        reads = []
        for job in jobs:
            if cancelled():
                return
            plan = prepare(job, job["dataset"])
            shape = tuple(b-a for a, b in zip(plan.lo, plan.hi))
            values = np.ndarray(shape, dtype="f4", buffer=buffer.buf, offset=offset, order="F")
            reads.append((plan, job["frame"], cache, limit, values))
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
