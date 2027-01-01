"""Remote reader microbenchmark. Run in a separate process, without Blender."""
import argparse
import asyncio
import csv
from itertools import product
from pathlib import Path
import random
import ssl
import sys
from time import perf_counter

import dask.array as da
import numpy as np
import zarr

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "microscopynodes/streaming"))
from multiscale import BlockCache, Level, Plan, read_plans

URL = "https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr"
BUDGET = 64 << 20
CACHE = BUDGET // 4
CASES = [(method, n) for method in ("current", "virtual", "direct") for n in (16, 32)]


class Meter:
    """Cap physical store reads across nested Dask and Zarr concurrency."""
    def reset(self, limit):
        self.gate = asyncio.Semaphore(limit)
        self.count = self.active = self.peak = self.retries = 0

    def install(self, store):
        get = store.get

        async def measured(*args, **kwargs):
            async with self.gate:
                self.count += 1
                self.active += 1
                self.peak = max(self.peak, self.active)
                try:
                    for attempt in range(3):
                        try:
                            async with asyncio.timeout(10):
                                return await get(*args, **kwargs)
                        except TimeoutError:
                            if attempt == 2:
                                raise
                            self.retries += 1
                            print("Retrying stalled chunk", args[:1], file=sys.stderr, flush=True)
                finally:
                    self.active -= 1
        store.get = measured


def views(full, shape, fine_pan):
    if full:
        yield "full", (0, 0, 0), shape
        return
    if fine_pan:
        for i in range(10):
            yield f"z{i}", (128, 128, 64+i), (256, 256, 128+i)
        return
    for name, x, z in [("initial", 128, 64), ("x64", 192, 64),
                       ("z8", 192, 72), ("back_z8", 192, 64), ("back_x64", 128, 64)]:
        yield name, (x, 128, z), (x+128, 256, z+64)


def make_level(array, channel, depth):
    data = da.from_zarr(array, chunks=(7, depth, 64, 64))
    return Level("s2", data, (1.,)*3, (0.,)*3, int(np.prod(data.chunksize))*data.dtype.itemsize,
                 source={"channel": channel}, axes="czyx")


def dask_read(level, cache, lo, hi, workers, output, previous):
    blocks = []
    for edge, a, b in zip(level.edges, lo, hi):
        blocks.append(range(int(edge.searchsorted(a, side="right"))-1, int(edge.searchsorted(b))))
    start = tuple(int(e[r.start]) for e, r in zip(level.edges, blocks))
    end = tuple(int(e[r.stop]) for e, r in zip(level.edges, blocks))
    plan = Plan(level, start, end, tuple(product(*blocks)), min(32, BUDGET//level.block_bytes))
    if previous and previous[:2] == (start, end):
        # The runtime retains the delivered box while the block key is unchanged.
        target = previous[2]
    elif (start, end) == (lo, hi):
        target = output
    else:
        target = np.empty(np.subtract(end, start), dtype=output.dtype, order="F")
    if previous is None or previous[:2] != (start, end):
        read_plans([(plan, 0, cache, CACHE, target)], workers=workers)
    if target is not output:
        output[:] = target[tuple(slice(a-i, b-i) for a, b, i in zip(lo, hi, start))]
    return len(plan.blocks), (start, end, target)


def direct_read(array, channel, lo, hi, output, previous):
    # Reuse the previous XYZ output on a one-axis pan. This is an optimistic
    # prototype, separate from the existing multi-channel decoded block LRU.
    start, end = list(lo), list(hi)
    if previous:
        old_lo, old_hi, old = previous
        axis, = np.flatnonzero(np.subtract(lo, old_lo))
        delta = lo[axis] - old_lo[axis]
        src, dst = np.moveaxis(old, axis, 0), np.moveaxis(output, axis, 0)
        if delta > 0:
            dst[:-delta] = src[delta:]
            start[axis] = old_hi[axis]
        else:
            dst[-delta:] = src[:delta]
            end[axis] = old_lo[axis]
    count = 0
    for z in range(start[2], end[2], 32):
        stop = min(z+32, end[2])
        output[start[0]-lo[0]:end[0]-lo[0], start[1]-lo[1]:end[1]-lo[1], z-lo[2]:stop-lo[2]] = (
            array[channel, z:stop, start[1]:end[1], start[0]:end[0]].T)
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--short-blocks", action="store_true", help="Follow-up pan test with eight-plane blocks")
    parser.add_argument("--fine-pan", action="store_true", help="Nine individual one-plane steps")
    parser.add_argument("--only", help="Repeat one strategy, e.g. virtual8:16")
    parser.add_argument("--product", choices=("volume", "labels"))
    args = parser.parse_args()
    opts = {"ssl": ssl.create_default_context(cafile="/etc/ssl/cert.pem")} if sys.platform == "darwin" else {}
    array = zarr.open_group(URL, mode="r", storage_options=opts)["s2"]
    assert array.chunks == (64, 1, 64, 64) and array.shape[0] == 7
    meter = Meter()
    meter.install(array.store)
    rows = csv.writer(sys.stdout, lineterminator="\n")
    rows.writerow("round,product,method,limit,view,blocks,gets,peak,seconds,retries".split(","))
    rng = random.Random(42)
    for channel, kind in enumerate(("volume", "labels")):
        if args.product and kind != args.product:
            continue
        references = {}
        for repeat in range(args.rounds):
            cases = ([("current", 16), ("virtual8", 16), ("virtual8", 32)] if args.short_blocks
                     else CASES.copy())
            if args.fine_pan:
                cases = [("current", 16), ("current", 32), ("virtual8", 32), ("virtual", 32), ("direct", 32)]
            rng.shuffle(cases)
            if args.full and not args.short_blocks:
                cases.extend([("virtual8", 16), ("virtual8", 32)])
            if args.only:
                cases = [(m, n) for m, n in cases if f"{m}:{n}" == args.only]
                if not cases:
                    parser.error("Unknown strategy for the selected experiment")
            for method, n in cases:
                cache, previous = BlockCache(), None
                level = make_level(array, channel, {"virtual": 32, "virtual8": 8}.get(method, 1))
                # All methods share one store-level cap. Nested Zarr calls
                # inside Dask otherwise multiply the intended concurrency.
                with zarr.config.set({"async.concurrency": n if method == "direct" else 10}):
                    for view, lo, hi in views(args.full, array.shape[:0:-1], args.fine_pan):
                        meter.reset(n)
                        start = perf_counter()
                        output = np.zeros(np.subtract(hi, lo), array.dtype if channel else "f4", order="F")
                        if method == "direct":
                            count = direct_read(array, channel, lo, hi, output, previous)
                            previous = lo, hi, output
                        else:
                            count, previous = dask_read(level, cache, lo, hi, n, output, previous)
                        elapsed = perf_counter()-start
                        if meter.retries:
                            print(kind, method, n, view, "retries", meter.retries, file=sys.stderr)
                        assert meter.count > 0 or view.startswith("back") or args.fine_pan, (method, view)
                        np.testing.assert_array_equal(output, references.setdefault(view, output))
                        rows.writerow([repeat+1, kind, method, n, view, count, meter.count, meter.peak,
                                       round(elapsed, 5), meter.retries])
                        sys.stdout.flush()


if __name__ == "__main__":
    main()
