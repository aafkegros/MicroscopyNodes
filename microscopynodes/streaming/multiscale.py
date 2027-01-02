"""Select visible blocks and resolution from pyramid metadata before reading voxels."""
from collections import OrderedDict, deque
from dataclasses import dataclass
from functools import cached_property
from itertools import product
from math import prod
from typing import Callable
import time
import zlib

import numpy as np
import dask
import dask.array as da


class ViewBudgetExceeded(ValueError):
    """No pyramid level can represent this view within its sample budget."""


class Frustum:
    def __init__(self, matrix):
        self.clip = np.array(matrix, dtype=float)
        # A view and an oriented slice cube each contribute six clip planes.
        m = self.clip.reshape(-1, 4, 4)
        w, xyz = m[:, 3:4], m[:, :3]
        self.planes = np.concatenate((w + xyz, w - xyz), axis=1).reshape(-1, 4)

    def visible_blocks(self, edges, first, stop):
        """Test the furthest block corner against each plane in a bounded tile."""
        visible = np.ones(stop - first, dtype=bool)
        for plane in self.planes:
            terms = []
            for normal, edge, i, j in zip(plane, edges, first, stop):
                # Same half-voxel bounds as classify(), including ragged edge blocks.
                coords = edge[i+1:j+1] if normal >= 0 else edge[i:j]
                terms.append(normal * (coords - .5))
            x, y, z = terms
            visible &= (x[:, None, None] + y[None, :, None] + z + plane[3]) >= -1e-6
        return visible

    def classify(self, lower, upper):
        """Return -1 outside, 0 intersecting, or 1 fully inside the frustum."""
        normals = self.planes[:, :3]
        center = (lower + upper - 1.) * .5
        distances = normals @ center + self.planes[:, 3]
        radius = np.abs(normals) @ ((upper - lower) * .5)
        if np.any(distances + radius < -1e-6):
            return -1
        return int(np.all(distances - radius >= -1e-6))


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
    # Supplied by the file reader. Local batches share only an identical array object.
    block_key: Callable[[tuple], tuple] | None = None
    storage_chunks: tuple[int, ...] | None = None

    def __post_init__(self):
        # Dask supports ragged chunks, including interior chunks after slicing.
        self.edges = []
        self.storage_edges = [np.cumsum((0, *chunks)) for chunks in self.array.chunks]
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

    @cached_property
    def bounds(self):
        """First and last voxel centers in reference space, with an exclusive upper bound."""
        first = np.asarray(self.offset)
        last = first + np.array([edge[-1] - 1 for edge in self.edges]) * self.step
        return first, last + 1

    def sampled(self, stride):
        if stride == (1, 1, 1):
            return self
        step = tuple(s * k for s, k in zip(self.step, stride))
        source = dict(self.source, stride=stride) if self.source else None
        return Level(f"{self.name}@{stride}", self.array, step, self.offset,
                     self.block_bytes, source, stride, self.axes, self.block_key)

    @cached_property
    def layout(self):
        # The worker may reopen a different chunk grid after a file replacement.
        return [zlib.crc32(edge.tobytes()) for edge in self.edges]

    def native_block(self, frame, index):
        """Map one planned XYZ block to its unsliced backing array and local selection."""
        positions = {"t": frame, "c": self.source["channel"] if self.source else 0}
        steps = dict(zip("xyz", self.stride))
        for axis, edges, i in zip("xyz", self.edges, index):
            positions[axis] = int(edges[i]) * steps[axis]
        block, selection = [], []
        for axis, edges in zip(self.axes, self.storage_edges, strict=True):
            start = positions[axis]
            if not 0 <= start < edges[-1]:
                raise IndexError(f"{axis} index {start} is out of bounds")
            part = int(edges.searchsorted(start, side="right")) - 1
            block.append(part)
            offset = start - int(edges[part])
            selection.append(slice(offset, None, steps[axis]) if axis in steps else offset)
        return tuple(block), tuple(selection)

    @cached_property
    def spatial_order(self):
        axes = "".join(a for a in self.axes if a in "xyz")
        axes += "".join(a for a in "xyz" if a not in axes)
        return tuple(axes.index(a) for a in "xyz")

    @cached_property
    def txyz(self):
        if self.axes == "txyz":
            return self.array
        if self.source is None:
            raise ValueError("A channel source is required to convert axes to TXYZ")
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
                   dict(source=data.source, path=data.internal_path, axes=axes, channel=data.ix, stride=stride),
                   axes=axes, storage_chunks=data._storage_chunks)


class BlockCache:
    """Bounded LRU of decoded blocks in storage order, before slicing."""
    def __init__(self):
        self.items = OrderedDict()
        self.nbytes = 0

    def trim(self, limit):
        while self.nbytes > limit and self.items:
            self.nbytes -= self.items.popitem(last=False)[1].nbytes

    def store(self, key, block, limit):
        if block.nbytes <= limit:
            previous = self.items.pop(key, None)
            if previous is not None:
                self.nbytes -= previous.nbytes
            self.trim(limit - block.nbytes)
            self.items[key] = block
            self.nbytes += block.nbytes


@dataclass
class Plan:
    level: Level
    lo: tuple
    hi: tuple
    blocks: tuple
    batch_size: int = 32
    intermediate: bool = False  # Host scheduling only. The reader handles one level.

    @property
    def sample_bytes(self) -> int:
        return prod(b-a for a, b in zip(self.lo, self.hi)) * self.level.array.dtype.itemsize

    @property
    def estimated_reads(self) -> int:
        """Cold reads for a native plan. Grouped blocks align to whole storage chunks."""
        level = self.level
        if not level.storage_chunks or level.stride != (1, 1, 1):
            return len(self.blocks)
        chunks = dict(zip(level.axes, level.storage_chunks, strict=True))
        counts = []
        for axis, edges in zip("xyz", level.edges):
            size = chunks.get(axis, 1)
            counts.append(np.diff((edges + size - 1) // size))
        if len(self.blocks) == prod(map(len, counts)):
            return prod(int(axis.sum()) for axis in counts)
        x, y, z = (axis.tolist() for axis in counts)
        return sum(x[i] * y[j] * z[k] for i, j, k in self.blocks)

    def read(self, frame, cache, cache_bytes, *, labels=False, cancelled=None, workers=1, progress=None):
        """Assemble XYZ samples, preserving categorical IDs before label meshing."""
        values = np.zeros(tuple(b-a for a, b in zip(self.lo, self.hi)),
                          dtype=self.level.array.dtype if labels else "f4", order="F")
        if not read_plans([(self, frame, cache, cache_bytes, values)], workers=workers,
                          cancelled=cancelled, progress=progress):
            return None
        return values

    def copy_block(self, values, index, block):
        start = [edge[i] for edge, i in zip(self.level.edges, index)]
        dst = tuple(slice(a-o, a-o+n) for a, o, n in zip(start, self.lo, block.shape))
        values[dst] = block


def _scatter(raw, targets):
    for plan, values, index, selection in targets:
        block = raw[selection]
        while block.ndim < 3:
            block = block[..., None]
        plan.copy_block(values, index, block.transpose(plan.level.spatial_order))


def read_plans(reads, *, workers=1, cancelled=None, ready_at=0., progress=None):
    """Read each backing block once and distribute slices to independent XYZ outputs."""
    pending: deque = deque()
    misses: dict[tuple, list] = {}
    batch_size = 32
    for plan, frame, cache, limit, values in reads:
        if cancelled and cancelled():
            return False
        cache.trim(limit)
        missing: deque = deque()
        level = plan.level
        for index in plan.blocks:
            part, selection = level.native_block(frame, index)
            key = level.block_key(part) if level.block_key else (id(level.array), part)
            target = (plan, values, index, selection)
            if key in misses:
                misses[key].append(target)
                continue
            block = cache.items.get(key)
            if block is None:
                misses[key] = [target]
                missing.append((key, part))
            else:
                cache.items.move_to_end(key)
                _scatter(block, [target])
        if missing:
            batch_size = min(batch_size, plan.batch_size)
            pending.append((level.array, missing, cache, limit))

    # Debounce only misses. A fully cached view is already in the output buffers.
    while pending and (remaining := ready_at - time.monotonic()) > 0:
        if cancelled and cancelled():
            return False
        time.sleep(min(remaining, .005))

    while pending:
        if cancelled and cancelled():
            return False
        tasks: list[da.Array] = []
        batches = []
        while pending and len(tasks) < batch_size:
            item = pending.popleft()
            array, missing, cache, limit = item
            key, part = missing.popleft()
            tasks.append(array.blocks[part])
            batches.append((cache, limit, key))
            if missing:
                pending.append(item)
        if workers == 1:
            results = dask.compute(*tasks, scheduler="synchronous")
        else:
            results = dask.compute(*tasks, scheduler="threads", num_workers=workers)
        for (cache, limit, key), raw in zip(batches, results, strict=True):
            _scatter(raw, misses.pop(key))
            # A view into a mapped array can retain more than its reported size.
            if raw.nbytes <= limit:
                cache.store(key, raw if raw.flags.owndata else raw.copy(), limit)
        del results
        if progress:
            progress()
    return True


def _candidate(level, view, budget, *, rejected=()):
    if (level.name, level.stride) in rejected:
        raise ViewBudgetExceeded(level.name)
    transform = np.diag([*level.step, 1.])
    transform[:3, 3] = level.offset
    local = Frustum(view.clip @ transform) if view else None
    # Reject whole subtrees of offscreen blocks before building compute tasks.
    pending = [(np.zeros(3, dtype=int), np.array([len(e)-1 for e in level.edges]))]
    blocks: list[tuple] = []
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
        if visibility == 0 and prod(map(int, stop-first)) > 65536:
            left, right = stop.copy(), first.copy()
            left[axis] = right[axis] = (first[axis]+stop[axis])//2
            pending.extend(((first, left), (right, stop)))
            continue
        if visibility == 0:
            mask = local.visible_blocks(level.edges, first, stop)
            if not mask.any():
                continue
            for i, edge in enumerate(level.edges):
                occupied = mask.any(axis=tuple(j for j in range(3) if j != i))
                indices = np.flatnonzero(occupied) + first[i]
                a[i], b[i] = edge[indices[0]], edge[indices[-1]+1]
        lower, upper = np.minimum(lower, a), np.maximum(upper, b)
        # Charge the dense sampled XYZ crop at the native dtype. Storage chunks
        # can span other frames/channels and are decoded separately.
        if prod(map(int, upper - lower)) * level.array.dtype.itemsize > budget:
            raise ViewBudgetExceeded(level.name)
        if visibility == 0:
            blocks.extend(zip(*[(axis + i).tolist() for axis, i in zip(mask.nonzero(), first)]))
        else:
            blocks.extend(product(*(range(i, j) for i, j in zip(first, stop))))
    if not blocks:
        return None
    # A different subdivision of the same view must not trigger a new read.
    if local and prod(len(e)-1 for e in level.edges) > 65536:
        blocks.sort()
    # Limit concurrent decoding independently. Even a single oversized source
    # chunk can supply a small crop or many strided views.
    batch_size = max(1, min(32, min(budget, 64 << 20) // max(level.block_bytes, 1)))
    return Plan(level, tuple(map(int, lower)), tuple(map(int, upper)), tuple(blocks), batch_size)


def plan_view(levels, view, budget, *, rejected=()):
    """Return the finest visible native level within the channel budget."""
    exceeded = False
    for level in levels:
        try:
            plan = _candidate(level, view, budget, rejected=rejected)
        except ViewBudgetExceeded:
            exceeded = True
            continue
        if plan is not None:
            return plan
    if exceeded:
        raise ViewBudgetExceeded("No visible level fits. Increase the Streaming Data Budget or narrow the view.")
    return None


def plan_dynamic(levels, view, budget, *, rejected=()):
    """Only subsample when even the coarsest native level is too large."""
    try:
        return plan_view(levels, view, budget, rejected=rejected)
    except ViewBudgetExceeded:
        pass

    # Powers of two keep samples aligned. Keep at least two per non-singleton axis.
    base = levels[-1]
    caps = tuple(1 << max(0, (int(edge[-1])-1).bit_length()-1) for edge in base.edges)
    factor = 2
    while factor <= max(caps):
        stride = tuple(min(factor, cap) for cap in caps)
        try:
            return _candidate(base.sampled(stride), view, budget, rejected=rejected)
        except ViewBudgetExceeded:
            factor *= 2
    raise ViewBudgetExceeded("No visible level fits. Increase the Streaming Data Budget or narrow the view.")


_PREVIEW_BYTES = 8 << 20
_PREVIEW_READS = 256


def plan_preview(levels: list[Level], view: Frustum | None, budget: int, *,
                 target: Plan | None, rejected=()) -> Plan | None:
    """Choose one cheap overview for a Dynamic target, or None to load it directly.

    Levels are finest first, as in plan_dynamic. Only native data is eligible.
    This decision is independent of the product and never changes the target.
    """
    if target is None or target.level.stride != (1, 1, 1):
        return None
    source = (target.level.source or {}).get("source", "")
    remote = str(source).startswith(("https://", "http://", "s3://"))

    def cost(plan):
        samples = plan.sample_bytes / _PREVIEW_BYTES
        return max(samples, plan.estimated_reads / _PREVIEW_READS) if remote else samples

    target_cost = cost(target)
    if target_cost <= 1:
        return None
    target_spacing = prod(target.level.step)
    for level in levels:
        if level.stride != (1, 1, 1) or prod(level.step) <= target_spacing:
            continue
        try:
            preview = _candidate(level, view, min(budget, _PREVIEW_BYTES), rejected=rejected)
        except ViewBudgetExceeded:
            continue
        if preview is not None and cost(preview) <= min(1., target_cost / 4):
            return preview
    return None


def plan_refinement(levels, view, budget, *, resident_step, target, rejected=()):
    """Take one native step toward the current target, or use the target directly."""
    if target is None or target.level.stride != (1, 1, 1):
        return target
    finest, resident = prod(target.level.step), prod(resident_step)
    for level in reversed(levels):
        if level.stride != (1, 1, 1) or not finest < prod(level.step) < resident:
            continue
        try:
            plan = _candidate(level, view, budget, rejected=rejected)
        except ViewBudgetExceeded:
            continue
        if plan is not None:
            plan.intermediate = True
            return plan
    return target
