"""Plan a Blender preview from pyramid metadata before reading any samples."""
from collections import OrderedDict
from dataclasses import dataclass
from math import prod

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
        lower, upper = np.asarray(bounds, dtype=float).T - 0.5
        normals = self.planes[:, :3]
        corners = np.where(normals >= 0, upper + self.halo, lower - self.halo)
        return bool(np.all((normals * corners).sum(axis=1) + self.planes[:, 3] >= -1e-6))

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
    array: da.Array  # Always T, X, Y, Z, with a single channel already selected.
    step: tuple
    offset: tuple
    block_bytes: int
    source: dict | None = None

    def __post_init__(self):
        # Dask supports ragged chunks, including interior chunks after slicing.
        self.edges = [np.cumsum((0, *axis)) for axis in self.array.chunks[1:]]

    @classmethod
    def from_channel(cls, data, reference):
        axes = data.source_axes_order or data.axes_order
        array = as_txyz(data._source_array, axes, data.ix)
        relative = np.linalg.solve(reference.affine_matrix, data.affine_matrix)
        step = tuple(relative.diagonal()[:3])
        if min(step) <= 0 or not np.allclose(relative[:3, :3], np.diag(step)):
            raise ValueError("In RAM requires aligned multiscale levels")
        source = data._source_array
        return cls(str(data.internal_path or data.dataset_resolution), array, step,
                   tuple(relative[:3, 3]), prod(source.chunksize) * source.dtype.itemsize,
                   dict(source=data.source, path=data.internal_path, axes=axes, channel=data.ix))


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

    def read(self, frame, cache, cache_bytes, *, workers=1):
        """Submit only visible blocks, keeping Dask tasks off Blender's RNA API."""
        level = self.level
        values = np.zeros(tuple(b-a for a, b in zip(self.lo, self.hi)), dtype="f4", order="F")
        cache.trim(cache_bytes)
        missing = []

        def copy(index, block):
            start = [edge[i] for edge, i in zip(level.edges, index)]
            dst = tuple(slice(a-o, a-o+n) for a, o, n in zip(start, self.lo, block.shape))
            values[dst] = block

        for index in self.blocks:
            key = (level.name, frame, index)
            if key in cache.items:
                cache.items.move_to_end(key)
                copy(index, cache.items[key])
            else:
                missing.append((index, key))
        if missing:
            xyz = level.array[frame]
            for i in range(0, len(missing), 32):
                batch = missing[i:i+32]
                tasks = [xyz.blocks[index] for index, _ in batch]
                if workers == 1:
                    results = dask.compute(*tasks, scheduler="synchronous")
                else:
                    results = dask.compute(*tasks, scheduler="threads", num_workers=workers)
                for (index, key), raw in zip(batch, results):
                    block = np.array(raw, dtype="f4", copy=True)
                    copy(index, block)
                    cache.store(key, block, cache_bytes)
        return values


def _candidate(level, view, budget):
    transform = np.diag([*level.step, 1.])
    transform[:3, 3] = level.offset
    local = Frustum(view.clip @ transform, view.pixels, view.halo) if view else None
    # Reject whole subtrees of offscreen blocks before building compute tasks.
    pending = [(np.zeros(3, dtype=int), np.array(level.array.numblocks[1:]))]
    blocks = []
    lower = np.array(level.array.shape[1:])
    upper = np.zeros(3, dtype=int)
    while pending:
        first, stop = pending.pop()
        a = np.array([edges[i] for edges, i in zip(level.edges, first)])
        b = np.array([edges[i] for edges, i in zip(level.edges, stop)])
        if local and not local(np.column_stack((a, b))):
            continue
        axis = int(np.argmax(stop-first))
        if stop[axis]-first[axis] > 1:
            left, right = stop.copy(), first.copy()
            left[axis] = right[axis] = (first[axis]+stop[axis])//2
            pending.extend(((first, left), (right, stop)))
            continue
        blocks.append(tuple(map(int, first)))
        lower, upper = np.minimum(lower, a), np.maximum(upper, b)
        # Allow 1/4 for cache. Estimate samples, mesh attributes and staging;
        # charge full source chunks even when only one time/channel is used.
        dense_bytes = prod(map(int, upper-lower)) * 24
        if dense_bytes + len(blocks)*level.block_bytes > budget * 3 // 4:
            raise ViewBudgetExceeded(level.name)
    if not blocks:
        return None
    pixels = local.pixel_size((lower+upper-1)/2) if local else 0.
    return Plan(level, tuple(map(int, lower)), tuple(map(int, upper)), tuple(blocks), pixels)


def plan_view(levels, view, budget, pixels_per_voxel):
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
        if view and candidate.pixels <= pixels_per_voxel:
            break
    if best is None and exceeded:
        raise ViewBudgetExceeded("No visible level fits. Increase RAM Limit or narrow the view.")
    return best
