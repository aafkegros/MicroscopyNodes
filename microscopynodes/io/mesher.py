"""Label surfaces in local XYZ voxel coordinates, independent of Blender and storage."""
from collections.abc import Iterator
from typing import Literal, NamedTuple

import numpy as np

if __package__:
    from .mesh_safety import MeshSafety, MeshWorkspace
else:  # standalone reader
    from mesh_safety import MeshSafety, MeshWorkspace

Backend = Literal["zmesh", "openvdb"]
_INT_MAX = np.iinfo(np.int32).max


class LabelMesh(NamedTuple):
    vertices: np.ndarray
    triangles: np.ndarray
    quads: np.ndarray
    oid: np.ndarray  # one ID per vertex


class ObjectMesh(NamedTuple):
    oid: int
    vertices: np.ndarray
    triangles: np.ndarray
    quads: np.ndarray


def _empty():
    return LabelMesh(np.empty((0, 3), "f4"), np.empty((0, 3), "i4"),
                     np.empty((0, 4), "i4"), np.empty(0, "i4"))


def _labels(data, *, ram):
    data = np.asarray(data)
    if data.ndim != 3:
        raise ValueError("Expected a 3D XYZ label array")
    kind = data.dtype.kind
    if kind == "f":
        if not np.all(np.isfinite(data) & (data >= 0) & (data < 2**64)):
            raise ValueError("Labelmask IDs must be finite non-negative integers below 2**64")
        if not np.all(data == np.floor(data)):
            raise ValueError("Labelmask IDs must be whole numbers")
    elif kind not in "uib" or (kind == "i" and np.any(data < 0)):
        raise ValueError("Labelmask IDs must be non-negative integers")
    if ram and data.size and int(data.max()) > _INT_MAX:
        raise ValueError("RAM label IDs must fit Blender's signed int32 attributes")
    # zmesh interprets the input bytes as native unsigned integers.
    return data.astype("u8" if kind == "f" else f"u{data.itemsize}", copy=False)


def _check_size(vertices, loops):
    if vertices > _INT_MAX or loops > _INT_MAX:
        raise OverflowError("Label mesh exceeds Blender's vertex or loop limit")


class LabelMesher:
    """Extract one closed surface per nonzero ID, including disconnected islands."""

    def __init__(self, backend: Backend, mesh_resolution: int = 0, *,
                 adaptivity: float | None = None, reduction_factor: int | None = None,
                 max_error: float | None = None):
        if backend not in ("openvdb", "zmesh"):
            raise ValueError(f"Unknown label mesher {backend!r}")
        if type(mesh_resolution) is not int or mesh_resolution < 0:
            raise ValueError("mesh_resolution must be a non-negative integer")
        if adaptivity is not None and not 0 <= adaptivity <= 1:
            raise ValueError("adaptivity must be between 0 and 1")
        if reduction_factor is not None and (type(reduction_factor) is not int or not 0 <= reduction_factor < 2**31):
            raise ValueError("reduction_factor must be a non-negative integer")
        if max_error is not None and not 0 <= max_error <= np.finfo("f4").max:
            raise ValueError("max_error must be finite and non-negative")
        self.backend = backend
        self.mesh_resolution = mesh_resolution
        # Round once to Blender RNA precision so a saved node requests the same cache.
        legacy = (0., .05, .3, .7)[min(mesh_resolution, 3)]
        self.adaptivity = float(np.float32(legacy if adaptivity is None else adaptivity))
        self.reduction_factor = mesh_resolution * 30 if reduction_factor is None else reduction_factor
        self.max_error = float(np.float32(mesh_resolution * 3 if max_error is None else max_error))

    @property
    def parameters(self) -> dict[str, int | float]:
        """Only values used by the active algorithm participate in reuse."""
        if self.backend == "openvdb":
            return {"adaptivity": self.adaptivity}
        if self.reduction_factor:
            return {"reduction_factor": self.reduction_factor, "max_error": self.max_error}
        return {"reduction_factor": 0}

    def mesh(self, labels_xyz: np.ndarray, *, safety: MeshSafety | None = None, cancelled=None) -> LabelMesh:
        """Combine surfaces for RAM with signed int32 indices and point IDs."""
        self.label_count = 0
        labels = _labels(labels_xyz, ram=True)
        work = MeshWorkspace(safety, labels, self.backend, cancelled) if safety else None
        if work and work.empty:
            return _empty()
        if self.backend == "openvdb":
            mesh = self._openvdb(labels, work)
            return mesh._replace(oid=mesh.oid.astype("i4", copy=False))

        vertices, triangles, ids = [], [], []
        offset = loops = 0
        for oid, points, faces, _ in self._zmesh(labels, work):
            loops += faces.size
            _check_size(offset + len(points), loops)
            if work:
                work.output(offset + len(points), loops // 3, 0)
            vertices.append(points)
            triangles.append(faces + offset)
            ids.append(np.full(len(points), oid, "i4"))
            offset += len(points)
        self.label_count = len(ids)
        if not vertices:
            return _empty()
        return LabelMesh(np.concatenate(vertices), np.concatenate(triangles),
                         np.empty((0, 4), "i4"), np.concatenate(ids))

    def iter_objects(self, labels_xyz: np.ndarray) -> Iterator[ObjectMesh]:
        """Yield locally indexed objects for file export, preserving uint64 IDs."""
        labels = _labels(labels_xyz, ram=False)
        if self.backend == "zmesh":
            yield from self._zmesh(labels)
        else:
            yield from _objects(self._openvdb(labels))

    def _zmesh(self, labels, work=None):
        if not labels.size:
            return
        import zmesh

        mesher = zmesh.Mesher((1, 1, 1))
        mesher.mesh(labels, close=True)
        if work:
            work.check(work.native, "zmesh extraction")
        for oid in mesher.ids():
            if work:
                work.check(work.native, "zmesh object")
            part = mesher.get(oid, normals=False, reduction_factor=self.reduction_factor,
                              max_error=self.max_error, voxel_centered=False)
            mesher.erase(oid)
            _check_size(len(part.vertices), part.faces.size)
            # close=True adds one background voxel on each side.
            yield ObjectMesh(int(oid), np.ascontiguousarray(part.vertices - 1, "f4"),
                             np.ascontiguousarray(part.faces, "i4"), np.empty((0, 4), "i4"))

    def _openvdb(self, labels, work=None):
        boxes = _boxes(labels, work)
        self.label_count = len(boxes)
        if not boxes:
            return _empty()
        if max(labels.shape) > 2**20:
            raise OverflowError("Label positions exceed safe float32 coordinates")
        import openvdb

        ids = np.asarray(list(boxes), dtype=labels.dtype)
        lower, upper = np.asarray(list(boxes.values())).transpose(1, 0, 2)
        if work:
            work.tables = len(ids) * 768
            work.check(work.native, "label tables")
        shape, step = _layout(upper - lower + 1)
        origins = np.column_stack(np.unravel_index(np.arange(len(ids)), shape)) * step + 2
        grid = openvdb.FloatGrid()
        for oid, lo, hi, origin in zip(ids, lower, upper, origins):
            crop = labels[tuple(slice(a, b + 1) for a, b in zip(lo, hi))]
            if work:
                work.grid(grid.memUsage(), crop)
            grid.copyFromArray(np.ascontiguousarray(crop == oid, "f4"), ijk=tuple(map(int, origin)))

        if work:
            work.grid(grid.memUsage())
        if self.adaptivity:
            vertices, triangles, quads = grid.convertToPolygons(0.5, self.adaptivity)
        else:
            vertices, quads = grid.convertToQuads(0.5)
            triangles = np.empty((0, 3), "i4")
        _check_size(len(vertices), triangles.size + quads.size)
        if work:
            work.output(len(vertices), len(triangles), len(quads))
        del grid
        slots = np.ravel_multi_index(tuple((vertices.astype(np.int64) // step).T), shape)
        vertices += (lower - origins)[slots]
        for faces in (triangles, quads):
            if np.any(slots[faces] != slots[faces[:, :1]]):
                raise ValueError("OpenVDB polygon spans multiple label slots")
        # A binary mask is positive inside, opposite to a signed distance field.
        return LabelMesh(vertices, np.ascontiguousarray(triangles[:, ::-1], "i4"),
                         np.ascontiguousarray(quads[:, ::-1], "i4"), ids[slots])


def _boxes(labels, work=None):
    """Merge XYZ bounds of constant-label X runs, bounding scratch space per slab."""
    boxes = {}
    if not labels.size:
        return boxes
    zyx = labels.T
    width = labels.shape[0]
    slab = work.slab if work else 1 << 19
    for base in range(0, labels.size, slab):
        if work:
            work.scan(min(slab, labels.size - base), len(boxes))
        values = zyx.flat[base:base + slab]
        ends = np.empty(len(values), bool)
        ends[:-1] = values[1:] != values[:-1]
        ends[width - 1 - base % width::width] = True
        ends[-1] = True
        stops = np.flatnonzero(ends)
        starts = np.r_[0, stops[:-1] + 1]
        keep = values[stops] != 0
        ids, index = np.unique(values[stops[keep]], return_inverse=True)
        lo = np.full((len(ids), 3), labels.shape, dtype=np.int64)
        hi = np.zeros_like(lo)
        for positions, bounds, reduce in ((starts, lo, np.minimum), (stops, hi, np.maximum)):
            xyz = np.unravel_index(base + positions[keep], zyx.shape)[::-1]
            reduce.at(bounds, index, np.column_stack(xyz))
        if work:
            work.scan(len(values), len(boxes) + len(ids))
        for oid, first, last in zip(ids, lo, hi):
            if oid in boxes:
                a, b = boxes[oid]
                first, last = np.minimum(a, first), np.maximum(b, last)
            boxes[oid] = first, last
    return boxes


def _layout(sizes):
    """Grow the shortest side first. Align slots to VDB leaves with zero guards."""
    step = (sizes.max(axis=0) + 4 + 7) // 8 * 8
    shape = np.ones(3, dtype=np.int64)
    while np.prod(shape) < len(sizes):
        shape[np.argmin(shape * step)] *= 2
    # Keep subvoxel precision (at least 1/16 voxel) in float32 world positions.
    if np.any(shape * step > 2**20):
        raise OverflowError("OpenVDB label layout exceeds safe float32 coordinates")
    return shape, step


def _objects(mesh):
    """Group vertices and faces once, then remap each object's indices locally."""
    order = np.argsort(mesh.oid, kind="stable")
    ids, starts, counts = np.unique(mesh.oid[order], return_index=True, return_counts=True)
    local = np.empty(len(order), "i4")
    local[order] = np.arange(len(order)) - np.repeat(starts, counts)

    def grouped(faces):
        owners = mesh.oid[faces[:, 0]]
        face_order = np.argsort(owners, kind="stable")
        sorted_faces = faces[face_order]
        offsets = np.searchsorted(owners[face_order], ids, side="right")
        return np.split(sorted_faces, offsets[:-1])

    for oid, start, count, triangles, quads in zip(ids, starts, counts, grouped(mesh.triangles),
                                                   grouped(mesh.quads)):
        yield ObjectMesh(int(oid), mesh.vertices[order[start:start + count]], local[triangles], local[quads])
