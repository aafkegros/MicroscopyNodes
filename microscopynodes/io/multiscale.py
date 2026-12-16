"""Plan a Blender preview from pyramid metadata before reading any samples."""
from collections import OrderedDict, deque
from dataclasses import dataclass
from functools import cached_property
from itertools import product
from math import floor, log2, prod

import numpy as np
import dask
import dask.array as da


class ViewBudgetExceeded(ValueError):
    """No pyramid level can represent this view within its sample budget."""


class Frustum:
    def __init__(self, matrix, pixels, halo=0):
        self.clip = np.array(matrix, dtype=float)
        self.pixels = tuple(pixels)
        self.halo = halo
        m = self.clip
        self.planes = np.concatenate((m[3] + m[:3], m[3] - m[:3]))

    def __call__(self, bounds):
        return self.classify(*np.asarray(bounds, dtype=float).T) >= 0

    def classify(self, lower, upper):
        """Return -1 outside, 0 intersecting, or 1 fully inside the frustum."""
        normals = self.planes[:, :3]
        center = (lower + upper - 1.) * .5
        distances = normals @ center + self.planes[:, 3]
        radius = np.abs(normals) @ ((upper - lower) * .5 + self.halo)
        if np.any(distances + radius < -1e-6):
            return -1
        return int(np.all(distances - radius >= -1e-6))

    def pixel_size(self, center):
        """Longest projected voxel edge at the center of the selected chunk box."""
        p = self.clip @ np.append(center, 1)
        if p[3] <= 0:
            return float("inf")
        # Derivative of the perspective divide, converted from NDC to pixels.
        delta = (self.clip[:2, :3] - np.outer(p[:2] / p[3], self.clip[3, :3])) / p[3]
        return float(np.linalg.norm(delta * np.asarray(self.pixels)[:, None] / 2, axis=0).max())


def as_txyz(array, axes, channel):
    if "c" in axes:
        array = da.take(array, channel, axis=axes.index("c"))
        axes = axes.replace("c", "")
    for axis in "txyz":
        if axis not in axes:
            array = array[..., None]
            axes += axis
    return array.transpose(*(axes.index(axis) for axis in "txyz"))


@dataclass
class Level:
    name: str
    array: da.Array
    step: tuple
    offset: tuple
    block_bytes: int
    source: dict | None = None
    # Extra stride applied to a native level. Defer Dask slicing until a
    # synchronous read. Interactive requests build the graph in the worker.
    stride: tuple = (1, 1, 1)
    axes: str = "txyz"

    def __post_init__(self):
        # Dask supports ragged chunks, including interior chunks after slicing.
        self.edges = []
        # Planning only needs chunk sizes. Avoid building a selection and
        # transpose graph for every channel of every unopened pyramid level.
        by_axis = dict(zip(self.axes, self.array.chunks))
        for axis, stride in zip("xyz", self.stride):
            chunks = by_axis.get(axis, (1,))
            edges = np.cumsum((0, *chunks))
            if stride > 1:
                # A global slice starts at voxel zero. Skip chunks containing
                # no sampled indices, exactly as Dask does for array[::stride].
                edges = np.unique((edges + stride - 1) // stride)
            self.edges.append(edges)

    def sampled(self, stride):
        if stride == (1, 1, 1):
            return self
        step = tuple(s * k for s, k in zip(self.step, stride))
        source = dict(self.source, stride=stride) if self.source else None
        return Level(f"{self.name}@{stride}", self.array, step, self.offset,
                     self.block_bytes, source, stride, self.axes)

    @cached_property
    def txyz(self):
        if self.axes == "txyz":
            return self.array
        return as_txyz(self.array, self.axes, self.source["channel"])

    def frame(self, index):
        x, y, z = self.stride
        return self.txyz[index, ::x, ::y, ::z]

    @classmethod
    def from_channel(cls, data, reference):
        axes = data.source_axes_order or data.axes_order
        relative = np.linalg.solve(reference.affine_matrix, data.affine_matrix)
        step = tuple(relative.diagonal()[:3])
        if min(step) <= 0 or not np.allclose(relative[:3, :3], np.diag(step)):
            raise ValueError("In RAM requires aligned multiscale levels")
        source = data._source_array
        name = str(data.internal_path or data.dataset_resolution)
        stride = tuple(map(int, data.min_rescale_xyz))
        if stride != (1, 1, 1):
            # Generated scales share a Zarr path, but have different block grids.
            name += f"@{stride}"
        return cls(name, source, step,
                   tuple(relative[:3, 3]),
                   data._source_chunk_bytes or prod(source.chunksize) * source.dtype.itemsize,
                   dict(source=data.source, path=data.internal_path, axes=axes, channel=data.ix, stride=stride), axes=axes)


class BlockCache:
    """One bounded cache per channel, shared by volume and surface outputs."""
    def __init__(self):
        self.items = OrderedDict()
        self.nbytes = 0

    def trim(self, limit):
        while self.nbytes > limit and self.items:
            self.nbytes -= self.items.popitem(last=False)[1].nbytes

    def store(self, key, block, limit):
        if block.nbytes <= limit:
            self.trim(limit - block.nbytes)
            self.items[key] = block
            self.nbytes += block.nbytes


@dataclass
class Plan:
    level: Level
    lo: tuple
    hi: tuple
    blocks: tuple
    pixels: float
    batch_size: int = 32

    def read(self, frame, cache, cache_bytes, *, workers=1, cancelled=None):
        """Single-plan entry point used by synchronous imports and renders."""
        values = np.zeros(tuple(b-a for a, b in zip(self.lo, self.hi)), dtype="f4", order="F")
        if read_plans([(self, frame, cache, cache_bytes, values)],
                      workers=workers, cancelled=cancelled):
            return values
        return None

    def copy_block(self, values, index, block):
        start = [edge[i] for edge, i in zip(self.level.edges, index)]
        dst = tuple(slice(a-o, a-o+n) for a, o, n in zip(start, self.lo, block.shape))
        values[dst] = block


def read_plans(reads, *, workers=1, cancelled=None):
    """Fill zeroed XYZ buffers with visible blocks, interleaving misses across channels."""
    pending = deque()
    batch_size = 32
    for plan, frame, cache, limit, values in reads:
        if cancelled and cancelled():
            return False
        cache.trim(limit)
        missing = deque()
        for index in plan.blocks:
            key = (plan.level.name, frame, index)
            if key in cache.items:
                cache.items.move_to_end(key)
                plan.copy_block(values, index, cache.items[key])
            else:
                missing.append(key)
        if missing:
            batch_size = min(batch_size, plan.batch_size)
            pending.append((plan.level.frame(frame), missing, plan, cache, limit, values))

    # Bound total tasks across all channels so cancellation and memory use
    # do not scale with the number of enabled channels.
    while pending:
        if cancelled and cancelled():
            return False
        tasks, targets = [], []
        while pending and len(tasks) < batch_size:
            item = pending.popleft()
            xyz, missing, plan, cache, limit, values = item
            key = missing.popleft()
            tasks.append(xyz.blocks[key[2]])
            targets.append((plan, cache, limit, values, key))
            if missing:
                pending.append(item)
        if workers == 1:
            results = dask.compute(*tasks, scheduler="synchronous")
        else:
            results = dask.compute(*tasks, scheduler="threads", num_workers=workers)
        for (plan, cache, limit, values, key), raw in zip(targets, results):
            block = np.array(raw, dtype="f4", copy=True)
            plan.copy_block(values, key[2], block)
            cache.store(key, block, limit)
        del results
    return True


def _candidate(level, view, budget):
    transform = np.diag([*level.step, 1.])
    transform[:3, 3] = level.offset
    local = Frustum(view.clip @ transform, view.pixels, view.halo) if view else None
    # Reject whole subtrees of offscreen blocks before building compute tasks.
    pending = [(np.zeros(3, dtype=int), np.array([len(e)-1 for e in level.edges]))]
    blocks = []
    lower = np.array([e[-1] for e in level.edges])
    upper = np.zeros(3, dtype=int)
    while pending:
        first, stop = pending.pop()
        a = np.array([edges[i] for edges, i in zip(level.edges, first)])
        b = np.array([edges[i] for edges, i in zip(level.edges, stop)])
        visibility = local.classify(a, b) if local else 1
        if visibility < 0:
            continue
        axis = int(np.argmax(stop-first))
        if visibility == 0 and stop[axis]-first[axis] > 1:
            left, right = stop.copy(), first.copy()
            left[axis] = right[axis] = (first[axis]+stop[axis])//2
            pending.extend(((first, left), (right, stop)))
            continue
        lower, upper = np.minimum(lower, a), np.maximum(upper, b)
        # Reserve 1/4 for the LRU. The dense staging/transfer/mesh buffers
        # stay resident, but only one batch of decoded source chunks does.
        dense_bytes = prod(map(int, upper-lower)) * 24
        remaining = budget * 3 // 4 - dense_bytes
        if remaining < level.block_bytes:
            raise ViewBudgetExceeded(level.name)
        # Entirely visible ranges need no more per-block plane tests.
        blocks.extend(product(*(range(i, j) for i, j in zip(first, stop))))
    if not blocks:
        return None
    pixels = local.pixel_size((lower+upper-1)/2) if local else 0.
    return Plan(level, tuple(map(int, lower)), tuple(map(int, upper)), tuple(blocks), pixels,
                min(32, remaining // max(level.block_bytes, 1)))


def plan_view(levels, view, budget, pixels_per_voxel, *, previous=None):
    """Levels are finest first. Budget takes priority over projected voxel size."""
    best = None
    exceeded = False
    for level in reversed(levels):
        try:
            candidate = _candidate(level, view, budget)
        except ViewBudgetExceeded:
            exceeded = True
            continue
        if candidate is None:
            continue
        best = candidate
        # Keep the current native level through small zoom fluctuations.
        threshold = pixels_per_voxel * (1.1 if previous is level else 1.)
        if view and candidate.pixels <= threshold:
            break
    if best is None and exceeded:
        raise ViewBudgetExceeded("No visible level fits. Increase RAM Limit or narrow the view.")
    return best


def plan_dynamic(levels, view, budget, pixels_per_voxel, previous=None):
    """Use native pyramid levels first, then sample the coarsest source."""
    base = levels[-1]
    try:
        native = plan_view(levels, view, budget, pixels_per_voxel, previous=previous)
    except ViewBudgetExceeded:
        native = None
    else:
        if native is None or native.level is not base or not view:
            return native

    # Whole powers of two keep sample indices aligned as the view changes.
    # Preserve at least two samples along each non-singleton axis.
    caps = tuple(1 << max(0, (int(edge[-1])-1).bit_length()-1) for edge in base.edges)
    factor = 2
    if native:
        target = pixels_per_voxel / native.pixels if native.pixels else max(caps)
        # Only relax the target to retain the current stride when zooming in.
        if previous is not None:
            current = max(previous.stride)
            if target < current <= target * 1.1:
                target = current
        factor = 1 << floor(log2(max(1., min(target, max(caps)))))
        if factor == 1:
            return native

    # Retry over-budget views using only chunk boundaries. No graph or pixel
    # data is needed. Stop once the next stride would exceed the pixel target.
    while factor <= max(caps):
        stride = tuple(min(factor, cap) for cap in caps)
        try:
            plan = _candidate(base.sampled(stride), view, budget)
        except ViewBudgetExceeded:
            factor *= 2
            continue
        if plan is None or not view or factor == max(caps) or plan.pixels * 2 > pixels_per_voxel:
            return plan
        factor *= 2
    raise ViewBudgetExceeded("No visible level fits. Increase RAM Limit or narrow the view.")
