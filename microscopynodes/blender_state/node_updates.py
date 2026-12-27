"""Edit one bound import in a live geometry tree, independently of its outputs."""
from typing import TypeAlias

import bpy

from ..blender_objects.channel_inputs import is_animated
from ..data_model import Affine, SourceImport, SourceModel, unique_channel_name, validate_channel_name
from ..io.artifacts import ChannelImportModel
from ..nodes.geometry.import_node import MicroscopyVolumeNode
from ..nodes.geometry.utilities._import_access import ImportSettings, applied_settings, is_bound, reference_level
from ..nodes.geometry import ImportMicroscopyMeshes, ImportMicroscopyVolume, affine as calibration
from . import streams
from .dataset import Dataset
from .import_pipeline import _reserved_slots, allocate_slot, check_units, node_request, run_import
from .sources import Import, is_managed_import, source_id, wrap_import


ImportNode: TypeAlias = bpy.types.Node | ImportMicroscopyVolume | ImportMicroscopyMeshes


def _target(target: ImportNode, *, allow_empty=False):
    node = getattr(target, "node", target)
    if not is_managed_import(node) or "Holder" not in node.inputs:
        raise TypeError("Expected a managed microscopy import node")
    if not all(name in node.inputs for name in ("original_path", "channel_ix", "Channel Affine Matrix")):
        raise ValueError("Missing microscopy import sockets")
    if not allow_empty and not is_bound(node):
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
    settings = applied_settings(node) if "Grid" in node.outputs else None
    run_import(_replacement_request(ds, node, source, settings), dataset=ds)
    return wrap_import(node)


def _replacement_request(ds, node, source, settings: ImportSettings | None, *, reload=False):
    """Validate a replacement before either the modal or synchronous preparation path."""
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
        force_remaking_files=reload,
    )
    if settings is None:
        return node_request(ds, {node: item})
    if settings.cache_option is None:
        raise ValueError("Choose a cache_option with update_storage() before replacing this source")
    return node_request(ds, {node: item}, cache_option=settings.cache_option,
                        cache_path=settings.cache_path or "", dynamic_scale=settings.resolution == "dynamic")


def _read_options(node, path=None):
    from ..file_to_array.options import read_source_options
    from ..ui.preferences import addon_preferences

    path = (node.file_path if path is None else path).strip()
    if not path:
        raise ValueError("Choose a microscopy file or URL")
    axes = node.get("_MiN_axes") if path == node.inputs["original_path"].default_value else None
    options = read_source_options(bpy.path.abspath(path), addon_preferences(), axes_order=axes)
    if not options or not options[0].sources:
        raise ValueError(f"No supported dataset found at {path}")
    return options


def refresh_choices(node: MicroscopyVolumeNode):
    """Refresh menu metadata explicitly. A redraw must never open the source."""
    from ..file_to_array.options import source_choices

    options = _read_options(node)
    choices = source_choices([level.sources[0] for level in options], options[0].sources)
    if node.file_path != node.get("_MiN_menu_path"):
        node["channel"] = 0
        node["resolution"] = -1 if node.cache_option == "IN_RAM" else 0
    node.set_choices(choices)
    node.import_error = ""
    return options


def _selected_source(node, ds, settings: ImportSettings, options):
    import numpy as np
    from ..file_to_array.options import select_source

    path, index = settings.path, settings.channel
    selected = 0 if settings.resolution == "dynamic" else settings.resolution
    current = applied_settings(node)
    same_file = path == current.path
    if path.startswith("array://"):
        if selected != 0:
            raise ValueError("An array has only resolution 0")
        stream = streams.stream_for_holder(ds.holder.object)
        if stream and same_file:
            for channel in stream.channels:
                data = channel.channel.data
                if data.source == path and data.ix == index:
                    return data.model_copy(update={"affine": calibration.absolute(node).tolist()})
        raise ValueError("The session array is unavailable. Supply a replacement source.")
    if options is None:
        options = _read_options(node, path)
    if selected >= len(options) or any(index >= len(option.sources) for option in options):
        raise ValueError("Channel or level unavailable. Refresh choices and select a valid entry.")
    source = select_source(options, selected, index, cache_option=settings.cache_option)
    if same_file and index == current.channel:
        # Keep manual registration in physical space. Native levels may also translate.
        previous = reference_level(node)
        if previous >= len(options):
            raise ValueError("The bound level is no longer available. Replace the source explicitly.")
        old = options[previous].sources[index].affine_matrix
        transform = calibration.absolute(node) @ np.linalg.solve(old, source.affine_matrix)
        source.affine = transform.tolist()
    return source


def validate_storage(location, path):
    """Validate a node's cache policy before adding or replacing an import."""
    from pathlib import Path
    from ..handle_blender_structs.min_keys import CACHE_OPTIONS

    if location not in {item[0] for item in CACHE_OPTIONS}:
        raise ValueError(f"Unknown storage location: {location}")
    if path and location != "PATH":
        raise ValueError("cache_path requires PATH storage")
    if location == "WITH_PROJECT" and not bpy.data.filepath:
        raise ValueError("Save the project before using project storage")
    if location == "PATH" and (not path or not Path(bpy.path.abspath(str(path))).is_dir()):
        raise ValueError("Choose an existing cache directory")
    return str(path or "")


def update_storage(node, cache_option, cache_path, resolution):
    """Use applied sockets, even while the node editor has unrelated pending edits."""
    ds, node = _target(node)
    current = applied_settings(node)
    location = current.cache_option if cache_option is None else cache_option
    if location is None:
        raise ValueError("Choose a cache_option for this legacy import")
    if cache_path is None and location == "PATH":
        cache_path = current.cache_path or ds.holder.object.get("_MiN_cache_path")
    if resolution == "current":
        resolution = current.resolution if location == "IN_RAM" else reference_level(node)
    elif resolution is None:
        resolution = "dynamic"
    settings = current._replace(resolution=resolution, cache_option=location,
                                cache_path=str(cache_path) if cache_path else None)
    run_import(_request_from_settings(ds, node, settings), dataset=ds)


def settings_request(node: MicroscopyVolumeNode, *, reload=False):
    """Use the editor's requested settings for both modal and synchronous Apply."""
    ds, node = _target(node, allow_empty=not node.inputs["original_path"].default_value)
    options = None
    if not node.file_path.startswith("array://") and node.get("_MiN_menu_path") != node.file_path:
        if node.cache_option != "IN_RAM":
            raise ValueError("Refresh the file's channel and scale choices before applying")
        # A new file resets the channel and scale. Read the resulting settings once.
        options = refresh_choices(node)
    return _request_from_settings(ds, node, node.requested_settings, options, reload=reload)


def _request_from_settings(ds, node, settings: ImportSettings, options=None, *, reload=False):
    level = settings.resolution
    if level == "dynamic":
        if settings.cache_option != "IN_RAM":
            raise ValueError("Select a fixed level for file storage")
    elif type(level) is not int or level < 0:
        raise ValueError("Expected a fixed zero-based level or dynamic resolution in RAM")
    validate_storage(settings.cache_option, settings.cache_path)
    source = _selected_source(node, ds, settings, options)
    if node.label:
        source.name = node.label
    return _replacement_request(ds, node, source, settings, reload=reload)
