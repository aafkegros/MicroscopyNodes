"""Read-only comparison of cold block reads and direct selections on EMBL Dino s2."""
import argparse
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, nargs="?", help="Optional cached s2 chromosome XYZ .npy")
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    opts = {"ssl": ssl.create_default_context(cafile="/etc/ssl/cert.pem")} if sys.platform == "darwin" else {}
    array = zarr.open_group(URL, mode="r", storage_options=opts)["s2"]
    expected = np.load(args.reference, mmap_mode="r") if args.reference else None
    level = Level("s2", da.from_zarr(array, chunks=array.chunks), (1.,)*3, (0.,)*3,
                  int(np.prod(array.chunks))*array.dtype.itemsize, source={"channel": 1}, axes="czyx")
    lo, hi = ((0, 0, 0), array.shape[:0:-1]) if args.full else ((128, 128, 80), (256, 256, 176))
    blocks = tuple((x, y, z) for x in range(lo[0]//64, (hi[0]+63)//64)
                   for y in range(lo[1]//64, (hi[1]+63)//64) for z in range(lo[2], hi[2]))
    roi = tuple(map(slice, lo, hi))
    shape = tuple(b-a for a, b in zip(lo, hi))
    reference = expected[roi] if expected is not None else None
    cases = [("dask", 16), ("dask", 32), ("direct", 10), ("direct", 16), ("direct", 32), ("slab", 32)]
    if args.full:
        cases = [("dask", 16), ("dask", 32), ("slab", 32)]
    rng = random.Random(42)
    print("round,method,concurrency,chunks,seconds", flush=True)
    for repeat in range(1 if args.full else 3):
        rng.shuffle(cases)
        for method, workers in cases:
            start = perf_counter()
            if method == "dask":
                output = np.zeros(shape, array.dtype, order="F")
                plan = Plan(level, lo, hi, blocks, 32)
                read_plans([(plan, 0, BlockCache(), 16 << 20, output)], workers=workers)
            else:
                with zarr.config.set({"async.concurrency": workers}):
                    if method == "direct":
                        output = array[1, *roi[::-1]].T
                    else:
                        output = np.empty(shape, array.dtype, order="F")
                        for z in range(lo[2], hi[2], 32):
                            end = min(z+32, hi[2])
                            output[:, :, z-lo[2]:end-lo[2]] = array[1, z:end, roi[1], roi[0]].T
            elapsed = perf_counter()-start
            if reference is None:
                reference = output
            np.testing.assert_array_equal(output, reference)
            print(f"{repeat+1},{method},{workers},{len(blocks)},{elapsed:.4f}", flush=True)


if __name__ == "__main__":
    main()
