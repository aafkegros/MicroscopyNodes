"""Independent complexity guard for RAM label meshes. All amounts are bytes."""
from dataclasses import dataclass
from math import prod

import numpy as np


class MeshComplexityExceeded(ValueError):
    """Retry a coarser selection without publishing a partial mesh."""


class MeshCancelled(Exception):
    """The consumer no longer needs this result."""


def payload_bytes(vertices, triangles, quads):
    return 16 * vertices + 12 * triangles + 16 * quads


@dataclass(frozen=True)
class MeshSafety:
    """Per-extraction safety thresholds, independent of streamed input bytes."""
    workspace: int = 1 << 30
    payload: int = 256 << 20

    def check(self, size, stage):
        if size > self.workspace:
            raise MeshComplexityExceeded(f"Label {stage} exceeds the mesh safety limit")

    def result(self, vertices, triangles, quads):
        if payload_bytes(vertices, triangles, quads) > self.payload:
            raise MeshComplexityExceeded("Label mesh exceeds the transfer safety limit")


def _boundaries(labels, slab, check):
    """Count both sides of touching IDs, one side of background and crop edges."""
    total = 0
    for axis in range(3):
        data = np.moveaxis(labels, axis, 0)
        total += np.count_nonzero(data[0]) + np.count_nonzero(data[-1])
        pairs = np.nditer((data[:-1], data[1:]), flags=["external_loop", "buffered", "zerosize_ok"],
                          buffersize=slab)
        for a, b in pairs:
            different = a != b
            total += np.count_nonzero(different & (a != 0)) + np.count_nonzero(different & (b != 0))
            check(total)
    return total


class MeshWorkspace:
    """Phase checks for one extraction. Native calls are only interruptible at their boundaries."""

    def __init__(self, safety, labels, backend, cancelled):
        self.safety = safety
        self.cancelled = cancelled
        self.tables = 0
        self.native = 0
        self.slab = min(1 << 19, max(1, safety.workspace // 512))
        self.check(0, "initialization")
        self.empty = not labels.size or not labels.any()
        if self.empty:
            return
        # Cold native workspace plus surface-dependent scratch. Recheck actual
        # grid and output sizes because voxel count alone cannot bound topology.
        if backend == "openvdb":
            self.native = 16 << 20
            per_face = 320
        else:
            self.native = (2 << 20) + prod(n + 2 for n in labels.shape) * labels.itemsize
            per_face = 352
        faces = _boundaries(labels, self.slab, lambda n: self.check(self.native + per_face*n, "surface"))
        self.native += faces * per_face
        self.check(self.native, "extraction")

    def check(self, extra, stage):
        if self.cancelled and self.cancelled():
            raise MeshCancelled()
        self.safety.check(self.tables + extra, stage)

    def scan(self, size, ids):
        # Flat run endpoints, inverse indices, coordinates and per-ID bounds.
        self.check(256 * size + 768 * ids, "bounds scan")

    def grid(self, size, crop=None):
        # Guards align each slot to an 8^3 leaf. Include a possible new root
        # branch and the boolean + float mask while copyFromArray is running.
        if crop is not None:
            leaves = prod((n + 9) // 8 for n in crop.shape)
            self.check(size + 5 * crop.size + 2560 * leaves + (1 << 20), "mask insertion")
        self.check(size + self.native, "OpenVDB extraction")

    def output(self, v, t, q):
        self.check(2 * payload_bytes(v, t, q) + 32 * v, "output conversion")
        self.safety.result(v, t, q)
