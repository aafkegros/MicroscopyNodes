"""Plan logical Dask reads without changing the source storage layout."""
from math import isqrt, prod

# Keep small levels fine-grained for viewport culling. On large levels,
# limit both task overhead and the extra data read for a small view.
TARGET_BLOCKS = 65_536
MAX_BLOCK_BYTES = 4 * 1024**2
# For remote, thin chunks, amortize Dask scheduling without turning small
# pans into large reads. The existing large-array task limit still applies.
REMOTE_BLOCK_BYTES = 512 * 1024
REMOTE_GROUP = 8


def read_chunks(shape, chunks, itemsize, axes, *, shards=None, max_chunks=None, remote=False):
    """Grow spatial reads in whole chunks, independently for each level.

    The task count is a target, not a reason to drop a level. Native chunks
    that already exceed the byte budget are left intact.
    """
    block = list(chunks)
    spatial = [i for i, axis in enumerate(axes) if axis in ("x", "y", "z")]
    while True:
        large = prod((n + b - 1) // b for n, b in zip(shape, block)) > TARGET_BLOCKS
        if not large and (not remote or shards or not spatial):
            break
        longest = max((min(shape[i], block[i]) for i in spatial), default=0)
        # Prefer growing the shortest side so a small ROI stays inexpensive.
        for i in sorted(spatial, key=block.__getitem__):
            if block[i] >= shape[i]:
                continue
            if not large and block[i] * 4 > longest:
                continue
            factor = 2
            if shards:
                # A block must divide the shard, including non-power-of-two grids.
                remaining = shards[i] // block[i]
                if remaining <= 1:
                    continue
                factor = next((f for f in range(2, isqrt(remaining) + 1) if remaining % f == 0),
                              remaining)
            candidate = block.copy()
            candidate[i] *= factor
            if max_chunks and prod(candidate) > max_chunks * prod(chunks):
                continue
            if not large and prod(candidate) > REMOTE_GROUP * prod(chunks):
                continue
            # Include all decoded channels and frames, even for one selected output.
            limit = MAX_BLOCK_BYTES if large else REMOTE_BLOCK_BYTES
            if itemsize * prod(map(min, shape, candidate)) <= limit:
                block = candidate
                break
        else:
            break
    return tuple(block)
