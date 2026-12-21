"""Test-only entry point for the standalone reader. Keep stdout for its protocol."""
from collections import OrderedDict
import json
from pathlib import Path
import sys
import weakref


def main():
    report, worker, *wheels = sys.argv[1:]
    sys.path.extend([*wheels, str(Path(worker).parent)])
    sys.argv = [worker, *wheels]

    import multiscale
    import reader_worker
    from zarr.storage import LocalStore

    # Record every fetch of a Zarr v2 chunk key, excluding metadata.
    chunks = []
    get = LocalStore.get

    async def fetch(store, key, *args, **kwargs):
        result = await get(store, key, *args, **kwargs)
        if result is not None and key.rsplit("/", 1)[-1].replace(".", "").isdigit():
            chunks.append((key, len(result)))
        return result

    LocalStore.get = fetch
    caches = weakref.WeakSet()
    hits = 0

    class Blocks(OrderedDict):
        def get(self, key, default=None):
            nonlocal hits
            block = super().get(key, default)
            if block is not None:
                hits += 1
            return block

    class Cache(multiscale.BlockCache):
        def __init__(self):
            super().__init__()
            self.items = Blocks()
            caches.add(self)

    multiscale.BlockCache = Cache
    read_plans = multiscale.read_plans

    def measure(reads, **kwargs):
        nonlocal hits
        hits = 0
        chunks.clear()
        complete = read_plans(reads, **kwargs)
        if complete:
            measurements = dict(chunks=chunks, hits=hits,
                                cache_bytes=sum(c.nbytes for c in caches),
                                dense_bytes=sum(values.nbytes for *_, values in reads))
            Path(report).write_text(json.dumps(measurements))
        return complete

    multiscale.read_plans = measure
    reader_worker.main()


if __name__ == "__main__":
    main()
