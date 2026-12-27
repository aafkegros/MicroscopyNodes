"""Calibration on import group instances. Blender stores holder-relative XYZ values."""
import bpy
import numpy as np
from nodebpy import geometry as g

from ...data_model import SourceModel


MATRIX = "Channel Affine Matrix"
COEFFICIENTS = tuple(f"Affine {row}{col}" for row in "XYZ" for col in "XYZT")


def group_name(name: str) -> str:
    """Leave a saved definition and its users intact when building new instances."""
    existing = bpy.data.node_groups.get(name)
    if existing is not None and COEFFICIENTS[0] not in existing.interface.items_tree:
        return name + " (Affine)"
    return name


def build(tree, matrix):
    """Append inputs after the existing interface so older socket indices stay stable."""
    with tree.inputs.panel("Affine", default_closed=True):
        coefficients = {}
        for index, name in enumerate(COEFFICIENTS):
            row, col = divmod(index, 4)
            coefficients[f"column_{col + 1}_row_{row + 1}"] = tree.inputs.float(
                name, default_value=float(row == col), force_non_field=True,
            )
    local = g.CombineMatrix(**coefficients, column_4_row_4=1.).o.matrix
    # The optional matrix input defaults to identity and still accepts custom GN links.
    return g.MultiplyMatrices(matrix, local).o.matrix


def _legacy(node):
    socket = node.inputs.get(MATRIX)
    if socket is None:
        raise ValueError(f"{node.name!r} is missing the affine input")
    if not socket.is_linked:
        return None
    helper = socket.links[0].from_node
    if helper.bl_idname != "FunctionNodeCombineMatrix" or not helper.name.startswith("channel_affine_"):
        raise ValueError(f"{node.name!r} has a custom linked affine matrix")
    return helper


def _sockets(node):
    if COEFFICIENTS[0] not in node.inputs:
        return []
    try:
        return [node.inputs[name] for name in COEFFICIENTS]
    except KeyError as exc:
        raise ValueError(f"{node.name!r} has an incomplete affine panel") from exc


def read(node) -> np.ndarray:
    """Return a detached holder-relative matrix, including a legacy linked helper."""
    local = np.eye(4)
    sockets = _sockets(node)
    helper = _legacy(node)
    if any(s.is_linked for s in sockets) or (helper is not None and any(s.is_linked for s in helper.inputs)):
        raise ValueError(f"{node.name!r} has linked affine coefficients")
    if sockets:
        local[:3] = np.asarray([s.default_value for s in sockets]).reshape(3, 4)
    if helper:
        values = [s.default_value for s in helper.inputs]
        return np.asarray(values).reshape(4, 4).T @ local
    return local


def absolute(node) -> np.ndarray:
    """Undo the physical offset applied before storing single-precision coefficients."""
    from ...blender_objects.holder import Holder
    from .utilities._import_access import is_bound

    holder = node.inputs["Holder"]
    if holder.is_linked or holder.default_value is None or not is_bound(node):
        raise ValueError("Reading calibration requires a bound import with a directly assigned holder")
    bounds = holder.default_value.get(Holder.DATASET_INTERMEDIATE_BBOX)
    if bounds is None:
        raise ValueError("The holder has no physical bounds for reading calibration")
    return translated(read(node), np.asarray(bounds[:3]))


def translated(matrix, offset) -> np.ndarray:
    """Apply the holder origin in double precision before converting to Blender floats."""
    values = np.array(matrix, dtype=float, copy=True)
    values[:3, 3] += offset
    return values


def check_writable(node):
    """Reject custom or animated transforms before changing any related Blender data."""
    from ...blender_objects.channel_inputs import is_animated

    helper = _legacy(node)
    sockets = _sockets(node)
    if helper:
        sockets.extend(helper.inputs)
    if not sockets or any(s.is_linked or is_animated(s, "default_value") for s in sockets):
        raise ValueError(f"{node.name!r} needs a managed affine without linked or animated values")
    if helper:
        SourceModel._validate_affine(read(node))
    return helper


def checked(matrix) -> np.ndarray:
    """Check that the transform stays finite and invertible at Blender socket precision."""
    with np.errstate(over="ignore"):
        values = np.asarray(matrix, dtype=np.float32)
    return np.asarray(SourceModel._validate_affine(values))


def _store(node, values):
    for name, value in zip(COEFFICIENTS, values[:3].flat, strict=True):
        node.inputs[name].default_value = float(value)


def bind(node, group, matrix):
    """Apply model calibration on data load, after preserving the old interface."""
    values = checked(matrix)
    migrate(node, group)
    _store(node, values)


def migrate(node, group):
    """Upgrade one static managed instance. Never rewrite a shared definition."""
    helper = check_writable(node)
    if helper is None:
        return
    values = checked(read(node))
    old_group = node.node_tree
    previous = [s.default_value for s in _sockets(node)]
    if not previous:
        node.node_tree = group.create_group()
    _store(node, values)
    stored = np.array([s.default_value for s in _sockets(node)]).reshape(3, 4)
    if not np.array_equal(stored, values[:3]):
        if previous:
            _store(node, np.asarray(previous).reshape(3, 4))
        else:
            node.node_tree = old_group
        raise ValueError(f"Could not preserve the affine on {node.name!r}")
    tree = node.id_data
    tree.links.remove(node.inputs[MATRIX].links[0])
    if not helper.outputs[0].is_linked:
        tree.nodes.remove(helper)


def write_all(changes):
    """Validate all targets before changing a shared binding or shifting the origin."""
    pending = []
    for node, matrix in changes:
        check_writable(node)
        pending.append((node, checked(matrix)))
    for node, values in pending:
        # A previous write may have split a shared helper.
        _write(node, values)


def _write(node, values):
    helper = _legacy(node)
    if helper is None:
        _store(node, values)
        return
    # Keep older graphs intact until an explicit data reload.
    if len(helper.outputs[0].links) > 1:
        tree = node.id_data
        private = tree.nodes.new(helper.bl_idname)
        private.name = helper.name
        private.label = helper.label
        private.parent = helper.parent
        private.location = helper.location
        private.location.y -= 150
        tree.links.new(private.outputs[0], node.inputs[MATRIX])
        helper = private
    for socket, value in zip(helper.inputs, values.T.flat, strict=True):
        socket.default_value = float(value)
    if COEFFICIENTS[0] in node.inputs:
        _store(node, np.eye(4))
