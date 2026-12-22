"""Edit one bound import in a live geometry tree, independently of its outputs."""
from typing import TypeAlias

import bpy

from ..blender_objects.channel_inputs import is_animated
from ..data_model import Affine, SourceImport, SourceModel, unique_channel_name, validate_channel_name
from ..io.artifacts import ChannelImportModel
from ..nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume, affine as calibration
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


def update_affine(node: ImportNode, affine: Affine) -> None:
    """Set one bound import's absolute 4×4 transform from XYZ voxels to physical dataset
    coordinates.

    Accepts a typed import wrapper or its Blender node. Pass the full invertible affine,
    including translation. All downstream uses of this node move together. Other imports and the
    holder bounds stay fixed. Linked or animated calibration inputs must be writable before
    updating.
    """
    ds, node = _target(node)
    holder = ds.holder
    values = calibration.translated(SourceModel._validate_affine(affine), -holder.dataset_intermediate_bbox[0])
    calibration.write_all([(node, values)])
    if streams.stream_for_holder(holder.object) is not None:
        streams._refresh_scene(ds.scene.scene)


def update_source(node: ImportNode, source: SourceModel) -> Import:
    """Replace the data and calibration of a bound import and return its typed wrapper.

    Pass the wrapper or its Blender node and a `SourceModel` in the dataset's physical unit. All
    outputs wired to this node see the new data. The bundle, shader and downstream links remain
    in place. Other imports of the same file are independent.

    The node label can change to match the new source. Replacement fails if it would overwrite
    linked or animated source settings.
    """
    if not isinstance(source, SourceModel):
        raise TypeError("Pass a SourceModel to update_source(). To reuse a grid, link its .o.grid output.")
    ds, node = _target(node)
    calibration.check_writable(node)
    for socket in node.inputs:
        if socket.name not in {"Include", "Normalized", "Channel Affine Matrix"} and (
                socket.is_linked or is_animated(socket, "default_value")):
            raise ValueError(f"Cannot replace linked or animated import input {socket.name!r}")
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
