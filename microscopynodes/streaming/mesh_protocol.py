"""Shared wire layout for a single label mesh. Also imported by the isolated reader."""
from dataclasses import dataclass

import numpy as np

if __package__:
    from ..io.mesh_safety import payload_bytes
    from ..io.mesher import LabelMesh
else:
    from mesh_safety import payload_bytes
    from mesher import LabelMesh


@dataclass(frozen=True)
class MeshLayout:
    vertices: int
    triangles: int
    quads: int
    max_id: int

    @property
    def size(self):
        return payload_bytes(self.vertices, self.triangles, self.quads)

    def validate(self, limit):
        counts = (self.vertices, self.triangles, self.quads, self.max_id)
        if any(type(n) is not int or not 0 <= n < 2**31 for n in counts):
            raise ValueError("Invalid mesh counts")
        if (3 * self.triangles + 4 * self.quads >= 2**31 or self.size > limit
                or bool(self.vertices) != bool(self.max_id)
                or self.triangles and self.vertices < 3 or self.quads and self.vertices < 4):
            raise ValueError("Invalid mesh payload")

    def arrays(self, buffer):
        """Four contiguous, naturally aligned ranges, including zero-length ranges."""
        if len(buffer) < self.size:
            raise ValueError("Truncated mesh segment")
        offset = 0
        parts = []
        for shape, dtype in (((self.vertices, 3), "f4"), ((self.triangles, 3), "i4"),
                             ((self.quads, 4), "i4"), ((self.vertices,), "i4")):
            part = np.ndarray(shape, dtype=dtype, buffer=buffer, offset=offset)
            parts.append(part)
            offset += part.nbytes
        return LabelMesh(*parts)
