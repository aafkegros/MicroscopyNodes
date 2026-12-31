"""Pack live and suspended RAM samples into the Blender holder mesh."""
import databpy as db
import numpy as np

from ..objects.holder import Holder
from .label_meshes import SLOT, pack_labels


def _saved_range(node):
    size = int(np.prod([node.inputs["Size " + axis].default_value for axis in "XYZ"]))
    return node.inputs["Vertex Offset"].default_value, size


def compact_saved(dataset):
    """Release unused ranges on a suspended holder without reopening any sources."""
    holder = dataset.holder.object
    if not holder.get(Holder.PACKED):
        return
    nodes = list(dataset._ram_imports())
    if not nodes:
        dataset.holder.enable_packed_volume_data(False)
    else:
        used = {_saved_range(node) for node in nodes if "Grid" in node.outputs}
        if sum((size + 2) // 3 for _, size in used) < len(holder.data.vertices):
            pack_samples(holder, (), nodes)


def pack_samples(holder, channels, offline):
    """Reuse unchanged samples from the mesh. Publish offsets only after the write succeeds."""
    masks = [c for c in channels if c.product == "label_mesh"]
    channels = [c for c in channels if c.product == "grid"]
    offline = list(offline)
    saved_masks = [n for n in offline if "Grid" not in n.outputs]
    previous = None
    ranges = []
    candidates = {}

    def saved(offset, size, label):
        nonlocal previous
        if previous is None:
            previous = db.named_attribute(holder, "position").reshape(-1)
        start = offset * 3
        if start < 0 or start + size > previous.size:
            raise ValueError(f"Invalid saved RAM range for {label!r}")
        return previous[start:start + size]

    def assign(key, values):
        # Independent reads can have the same request key but different final bytes.
        matches = candidates.setdefault(key, [])
        for i in matches:
            other = ranges[i]
            if (values.ctypes.data == other.ctypes.data
                    or memoryview(values).cast("B") == memoryview(other).cast("B")):
                return i
        matches.append(len(ranges))
        ranges.append(values)
        return len(ranges) - 1

    live = []
    for channel in channels:
        data = channel.channel.data
        source = id(channel.static_level.array) if data.is_anonymous else data.source
        key = (source, data.ix, channel.key, channel.shape, channel.scale)
        values = channel.values
        if values is None:
            values = saved(channel.vertex_offset, int(np.prod(channel.shape)), channel.channel.name)
        live.append(assign(key, values))

    frozen = []
    for node in offline:
        if "Grid" not in node.outputs:
            continue
        offset, size = _saved_range(node)
        index = assign((offset, size), saved(offset, size, node.label))
        frozen.append((node.inputs["Vertex Offset"], index))

    if masks or saved_masks or SLOT in holder.data.attributes:
        offsets = pack_labels(holder, ranges, masks, saved_masks)
    else:
        offsets = Holder.pack_volume_data(holder, ranges)
    for channel, index in zip(channels, live):
        channel.vertex_offset = offsets[index]
    for socket, index in frozen:
        socket.default_value = offsets[index]
