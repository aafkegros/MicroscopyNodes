"""Rechunk the EMBL Dino masks pyramid into a new local OME-Zarr v2 store.

Run with zarr 3.4.2 and numpy. Interrupted copies can resume with the same
arguments. Keep the source immutable until the copy completes.
"""
import argparse
from copy import deepcopy
from itertools import product
from pathlib import Path
import ssl
import sys

import numpy as np
import zarr

URL = "https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr"
CHUNKS = (1, 32, 64, 64)


def tiles(shape):
    # All channels share a source block. Bound scratch space by also tiling Y/X.
    steps = (32, 256, 256)
    for start in product(*(range(0, n, d) for n, d in zip(shape[1:], steps, strict=True))):
        yield (slice(None), *(slice(i, i+d) for i, d in zip(start, steps)))


def copy_pyramid(source, output, finest, workers):
    if output.exists():
        raise FileExistsError(f"Destination already exists: {output}")
    opts = {}
    if source.startswith("https://") and sys.platform == "darwin":
        opts["storage_options"] = {"ssl": ssl.create_default_context(cafile="/etc/ssl/cert.pem")}
    src = zarr.open_group(source, mode="r", **opts)
    attrs = deepcopy(dict(src.attrs))
    scale, = attrs["multiscales"]
    if [a["name"] for a in scale["axes"]] != list("czyx"):
        raise ValueError("This script expects the Dino CZYX pyramid.")
    paths = [d["path"] for d in scale["datasets"]]
    scale["datasets"] = scale["datasets"][paths.index(finest):]
    partial = output.with_name(output.name + ".partial")
    marker = dict(source=source, finest=finest, chunks=list(CHUNKS))
    if partial.exists():
        dst = zarr.open_group(partial, mode="r+")
        if dst.attrs.get("_copy") != marker:
            raise ValueError(f"Unrelated or incompatible partial copy: {partial}")
    else:
        partial.mkdir(parents=True)
        dst = zarr.open_group(partial, mode="a", zarr_format=2)
        dst.attrs["_copy"] = marker
    with zarr.config.set({"async.concurrency": workers}):
        for item in reversed(scale["datasets"]):
            name = item["path"]
            a = src[name]
            if name in dst:
                b = dst[name]
                if (b.shape, b.dtype, b.chunks) != (a.shape, a.dtype, CHUNKS):
                    raise ValueError(f"Incompatible partial array: {name}")
            else:
                b = dst.create_array(name, shape=a.shape, chunks=CHUNKS, dtype=a.dtype,
                                     fill_value=a.fill_value, attributes=dict(a.attrs),
                                     chunk_key_encoding={"name": "v2", "separator": "/"})
            regions = list(tiles(a.shape))
            done = dst.attrs.get(name, 0)
            for i, region in enumerate(regions[done:], start=done+1):
                values = a[region]
                b[region] = values
                np.testing.assert_array_equal(b[region], values)
                dst.attrs[name] = i
                print(f"{name} {i}/{len(regions)} verified", flush=True)
    dst.attrs.put(attrs)
    if output.exists():
        raise FileExistsError(output)
    partial.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", default=URL, help="Local original store or EMBL URL")
    parser.add_argument("--finest", choices=["s0", "s1", "s2", "s3", "s4"], default="s0",
                        help="Start of the retained pyramid. Default keeps every level.")
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    copy_pyramid(args.source, args.output, args.finest, args.workers)
