"""Edit one bound import in a live geometry tree, independently of its outputs."""
from typing import TypeAlias

import bpy

from ..blender_objects.channel_inputs import is_animated
from ..data_model import Affine, SourceImport, SourceModel, unique_channel_name, validate_channel_name
from ..io.artifacts import ChannelImportModel
from ..nodes.geometry.import_node import MicroscopyVolumeNode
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
    if node.get("_MiN_unloaded") and not allow_empty:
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
    storage = {}
    if "Grid" in node.outputs:
        location, path = applied_storage(node)
        if location is None:
            raise ValueError("Choose a cache_option with update_storage() before replacing this source")
        dynamic = "Scale Mode" in node.inputs and node.inputs["Scale Mode"].default_value == "Multiscale"
        storage = dict(cache_option=location, cache_path=path, dynamic_scale=dynamic)
    run_import(replacement_request(ds, node, source, **storage), dataset=ds)
    return wrap_import(node)


def replacement_request(ds, node, source, *, reload=False, **storage):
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
    return node_request(ds, {node: item}, **storage)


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


def _selected_source(node, ds, settings=None):
    import numpy as np
    from ..file_to_array.options import select_source

    path, index, level, location, _ = settings or node.requested_settings
    inputs = node.inputs
    same_file = path == inputs["original_path"].default_value
    if path.startswith("array://"):
        if level not in (-1, 0):
            raise ValueError("An array has only resolution 0")
        stream = streams.stream_for_holder(ds.holder.object)
        if stream and same_file:
            for channel in stream.channels:
                data = channel.channel.data
                if data.source == path and data.ix == index:
                    return data.model_copy(update={"affine": calibration.absolute(node).tolist()})
        raise ValueError("The session array is unavailable. Supply a replacement source.")
    if settings is None and node.get("_MiN_menu_path") != path:
        if location != "IN_RAM":
            raise ValueError("Refresh the file's channel and scale choices before applying")
        options = refresh_choices(node)
        _, index, level, _, _ = node.requested_settings
    else:
        options = _read_options(node, path)
    selected = max(0, level)
    if selected >= len(options) or any(index >= len(option.sources) for option in options):
        raise ValueError("Channel or level unavailable. Refresh choices and select a valid entry.")
    source = select_source(options, selected, index, cache_option=location)
    if same_file and index == inputs["channel_ix"].default_value:
        # Keep manual registration in physical space. Native levels may also translate.
        previous = inputs["scale"].default_value
        if previous >= len(options):
            raise ValueError("The bound level is no longer available. Replace the source explicitly.")
        old = options[previous].sources[index].affine_matrix
        transform = calibration.absolute(node) @ np.linalg.solve(old, source.affine_matrix)
        source.affine = transform.tolist()
    return source


def storage_settings(location, path):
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


def applied_storage(node):
    if isinstance(node, MicroscopyVolumeNode):
        return node.applied_settings[3:]
    if "Source" in node.inputs and node.inputs["Source"].default_value == "In RAM":
        return "IN_RAM", ""
    # Legacy groups store a resolved directory. A holder default is only
    # evidence when it resolves to the same location as the actual socket.
    from pathlib import Path
    from ..io.generate import channel_cache_path

    root = node.inputs["cache_dir"].default_value
    if not root:
        return None, ""
    holder = node.inputs["Holder"].default_value
    policy = holder.get("_MiN_cache_option") if holder else None
    path = holder.get("_MiN_cache_path", "") if holder else ""
    actual = Path(bpy.path.abspath("//" if root == "/" else root))
    for option in dict.fromkeys((policy, "WITH_PROJECT", "TEMPORARY")):
        if option not in {"WITH_PROJECT", "TEMPORARY", "PATH"}:
            continue
        if (option == "WITH_PROJECT" and not bpy.data.filepath) or (option == "PATH" and not path):
            continue
        if Path(channel_cache_path(option, path, "")).parent == actual:
            return option, path if option == "PATH" else ""
    return ("PATH", str(actual)) if actual.is_absolute() and root != "/" else (None, "")


def update_storage(node, cache_option, cache_path, resolution):
    """Use applied sockets, even while the node editor has unrelated pending edits."""
    ds, node = _target(node)
    option, directory = applied_storage(node)
    location = option if cache_option is None else cache_option
    if location is None:
        raise ValueError("Choose a cache_option for this legacy import")
    if cache_path is None and location == "PATH":
        cache_path = directory or ds.holder.object.get("_MiN_cache_path")
    root = storage_settings(location, cache_path)
    inputs = node.inputs
    if resolution == "current":
        dynamic = "Scale Mode" in inputs and inputs["Scale Mode"].default_value == "Multiscale"
        level = -1 if dynamic and location == "IN_RAM" else inputs["scale"].default_value
    elif resolution in (None, "dynamic") and location == "IN_RAM":
        level = -1
    elif type(resolution) is int and resolution >= 0:
        level = resolution
    else:
        raise ValueError("Expected a fixed zero-based level or dynamic resolution in RAM")
    settings = inputs["original_path"].default_value, inputs["channel_ix"].default_value, level, location, root
    request = _storage_request(ds, node, settings, reload=False)
    run_import(request, dataset=ds)


def settings_request(node: MicroscopyVolumeNode, *, reload=False):
    """Prepare a single node's pending edits, keeping the previous binding live."""
    ds, node = _target(node, allow_empty=not node.inputs["original_path"].default_value)
    _, _, level, location, path = node.requested_settings
    if level == -1 and location != "IN_RAM":
        raise ValueError("Select a fixed level for file storage")
    storage_settings(location, path)
    return _storage_request(ds, node, None, reload=reload)


def _storage_request(ds, node, settings, *, reload):
    source = _selected_source(node, ds, settings)
    _, _, level, location, path = settings or node.requested_settings
    if node.label:
        source.name = node.label
    return replacement_request(ds, node, source, reload=reload, cache_option=location,
                               cache_path=path, dynamic_scale=level == -1)
