"""Edit one bound import in a live geometry tree, independently of its outputs."""
from typing import TypeAlias

import bpy
import numpy as np

from ..blender_objects.channel_inputs import is_animated
from ..data_model import Affine, SourceImport, SourceModel, unique_channel_name, validate_channel_name
from ..io.artifacts import ChannelImportModel
from ..nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume, builders as geometry
from . import streams
from .dataset import Dataset
from .import_pipeline import _reserved_slots, allocate_slot, bind_pending_imports, check_units
from .sources import Import, source_id, wrap_import


ImportNode: TypeAlias = bpy.types.Node | ImportMicroscopyVolume | ImportMicroscopyMeshes


def _target(target: ImportNode):
    node = getattr(target, "node", target)
    if not isinstance(node, bpy.types.GeometryNodeGroup) or "Holder" not in node.inputs:
        raise TypeError("Expected a managed microscopy import node")
    if not all(name in node.inputs for name in ("original_path", "channel_ix", "Channel Affine Matrix")):
        raise ValueError("Missing microscopy import sockets")
    if node.get("_MiN_unloaded"):
        raise ValueError("Finish the import before updating this node")
    holder = node.inputs["Holder"]
    if holder.is_linked or holder.default_value is None:
        raise ValueError("The import needs a directly assigned holder")
    dataset = Dataset.from_holder(holder.default_value)
    if node not in dataset._imports():
        raise ValueError("The import does not belong to this holder")
    return dataset, node


def _editable_matrix(node):
    matrix = geometry.import_affine(node)
    if matrix is None or any(s.is_linked or is_animated(s, "default_value") for s in matrix.inputs):
        raise ValueError("The import needs a managed affine without linked or animated values")
    return matrix


def update_affine(node: ImportNode, affine: Affine) -> None:
    """Set the absolute XYZ calibration on all imports sharing this node's source."""
    ds, node = _target(node)
    holder = ds.holder
    values = np.asarray(SourceModel._validate_affine(affine), dtype=np.float64)
    values[:3, 3] -= holder.dataset_intermediate_bbox[0]
    # Validate every use before writing any matrix, including hidden siblings.
    targets = [(n, _editable_matrix(n)) for n in ds._bound_imports(source_id(node))]
    for target, matrix in targets:
        geometry.write_affine(target, matrix, values)
    if streams.stream_for_holder(holder.object) is not None:
        streams._refresh_scene(ds.scene.scene)


def _reuse(ds, node, source):
    holder = ds.holder.object
    owner, original = _target(source)
    if owner.holder.object != holder:
        raise ValueError("Use a SourceModel to transfer data between datasets")
    if ("Grid" in node.outputs) != ("Grid" in original.outputs):
        raise ValueError("Choose an import with the same product type (grid or label mesh)")
    if source_id(original) == source_id(node):
        return
    _editable_matrix(original)
    stream = streams.stream_for_holder(holder)
    if holder["_MiN_cache_option"] == "IN_RAM" and stream is None:
        raise ValueError("Reload the existing RAM sources before changing bindings")
    previous = source_id(node)
    geometry.reuse_import(node, original, preserve_display=True)
    node.label = original.label
    node["_MiN_source_id"] = source_id(original)
    if stream is not None:
        if next(ds._bound_imports(previous), None) is None:
            stream.drop_source(previous)
        streams._refresh_scene(ds.scene.scene)


def update_source(node: ImportNode, source: SourceModel | Import) -> Import:
    """Rebind just this import, preserving the bundle, shader and downstream links.

    A SourceModel prepares data. A typed import reuses an existing product
    from this holder. All outputs wired to this instance see the change.
    """
    ds, node = _target(node)
    _editable_matrix(node)
    for socket in node.inputs:
        if socket.name not in {"Include", "Normalized", "Channel Affine Matrix"} and (
                socket.is_linked or is_animated(socket, "default_value")):
            raise ValueError(f"Cannot replace linked or animated import input {socket.name!r}")
    if isinstance(source, Import):
        _reuse(ds, node, source)
        return wrap_import(node)
    if not isinstance(source, SourceModel):
        raise TypeError("Expected a SourceModel or a typed import node")
    check_units(ds, source)
    SourceModel._validate_affine(source.affine)
    key = source_id(node)
    names = {n.label for n in node.id_data.nodes if n != node and "_MiN_source_id" in n}
    if any(other != node for other in ds._bound_imports(key)):
        slot = allocate_slot(source, _reserved_slots(ds))
    else:
        slot = int(key.removeprefix("ch_id"))
    name = unique_channel_name(validate_channel_name(source.name), names)
    grid = "Grid" in node.outputs
    item = SourceImport(
        data=source, slot=slot, name=name,
        products={"grid": ChannelImportModel()} if grid else {"label_mesh": ChannelImportModel()},
        mesh_resolution=0 if grid else node.inputs["resolution"].default_value,
    )
    bind_pending_imports(ds, {node: item})
    # Maintain the panel's reload hint after replacing the last source.
    holder = ds.holder.object
    if not any(source_id(n) != item.identifier and not n.get("_MiN_unloaded") for n in ds._imports()):
        holder["_MiN_source"] = source.source
        if holder["_MiN_scale"] != "DYNAMIC":
            holder["_MiN_scale"] = str(source.dataset_resolution)
    return wrap_import(node)
