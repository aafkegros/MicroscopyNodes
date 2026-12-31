"""Pack label surfaces after the holder's loose grid vertices."""
import bpy
import numpy as np

from ..io.mesher import LabelMesh
from ..objects.holder import Holder

SLOT = "_MiN_label_slot"


def saved_labels(mesh):
    """Recover complete surfaces from Blender when another delivery changes."""
    if SLOT not in mesh.attributes:
        return
    starts = np.empty(len(mesh.polygons) + 1, "i4")
    mesh.polygons.foreach_get("loop_start", starts[:-1])
    starts[-1] = len(mesh.loops)
    corners = np.empty(len(mesh.loops), "i4")
    mesh.loops.foreach_get("vertex_index", corners)
    slots = np.empty(len(mesh.polygons), "i4")
    ids = np.empty_like(slots)
    mesh.attributes[SLOT].data.foreach_get("value", slots)
    mesh.attributes["oid"].data.foreach_get("value", ids)
    positions = np.empty((len(mesh.vertices), 3), "f4")
    mesh.vertices.foreach_get("co", positions.ravel())
    # Each delivery is contiguous and contains triangles followed by quads.
    for faces in np.split(np.arange(len(slots)), np.flatnonzero(np.diff(slots)) + 1):
        first, end = faces[0], faces[-1] + 1
        indices = corners[starts[first]:starts[end]]
        lo, hi = indices.min(), indices.max() + 1
        local = indices - lo
        sizes = np.diff(starts[first:end+1])
        n = 3 * np.count_nonzero(sizes == 3)
        oid = np.zeros(hi - lo, "i4")
        oid[local] = np.repeat(ids[first:end], sizes)
        yield int(slots[first]), LabelMesh(positions[lo:hi], local[:n].reshape(-1, 3),
                                          local[n:].reshape(-1, 4), oid)


def _build_mesh(ranges, labels):
    """Build off-object so a failed topology write leaves the previous frame intact."""
    mesh = bpy.data.meshes.new("Microscopy data")
    try:
        extra = sum(len(result.vertices) for result in labels.values())
        positions, offsets = Holder.packed_positions(ranges, extra)
        total = len(positions)
        count = total - extra
        corners, starts, slots, ids = [], [], [], []
        loop = 0
        for slot, result in labels.items():
            vertices, triangles, quads, oid = result
            positions[count:count+len(vertices)] = vertices
            for faces in (triangles, quads):
                if not len(faces):
                    continue
                if faces.min() < 0 or faces.max() >= len(vertices):
                    raise ValueError("Invalid vertex index in label mesh")
                corners.append(faces.ravel() + count)
                starts.append(loop + np.arange(len(faces), dtype="i4") * faces.shape[1])
                slots.append(np.full(len(faces), slot, "i4"))
                ids.append(oid[faces[:, 0]])
                loop += faces.size
            count += len(vertices)
        if total:
            mesh.vertices.add(total)
            mesh.vertices.foreach_set("co", positions.ravel())
        if loop:
            mesh.loops.add(loop)
            mesh.polygons.add(sum(map(len, starts)))
            mesh.polygons.foreach_set("loop_start", np.concatenate(starts))
            mesh.attributes[".corner_vert"].data.foreach_set("value", np.concatenate(corners))
            for name, parts in ((SLOT, slots), ("oid", ids)):
                mesh.attributes.new(name, "INT", "FACE").data.foreach_set("value", np.concatenate(parts))
            mesh.update(calc_edges=True)
            if mesh.validate():
                raise ValueError("Invalid label mesh topology")
        return mesh, offsets
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise


def pack_labels(holder, ranges, channels, offline):
    """Keep saved slots stable. Shared results occupy one slot even for multiple nodes."""
    old = holder.data
    managed = SLOT in old.attributes
    allowed = {"position", "sharp_face"}
    if managed:
        allowed.update({SLOT, "oid"})
    if (old.users > 1 or old.shape_keys or old.materials or ((old.edges or old.polygons) and not managed)
            or any(not attr.name.startswith(".") and attr.name not in allowed for attr in old.attributes)):
        raise ValueError("Cannot replace a shared or customized stream holder")
    keep = {node.inputs["Mesh Slot"].default_value for node in offline}
    keep.update(c.mesh_slot for c in channels if c.values is None and c.key)
    labels = {slot: data for slot, data in saved_labels(old) if slot in keep} if keep - {0} else {}
    assigned = {}
    slots = []
    slot = 0
    for channel in channels:
        result = channel.values
        if result is None:
            slots.append(channel.mesh_slot if channel.key else 0)
            continue
        if id(result) not in assigned:
            slot += 1
            while slot in labels:
                slot += 1
            assigned[id(result)] = slot
            labels[slot] = result
        slots.append(assigned[id(result)])
    mesh, offsets = _build_mesh(ranges, labels)
    holder.data = mesh
    if not old.users:
        bpy.data.meshes.remove(old)
    for channel, index in zip(channels, slots, strict=True):
        channel.mesh_slot = index
    return offsets
