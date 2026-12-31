"""Read dataset settings from the panel and restore them from a selected holder."""
import bpy
import numpy as np
from nodebpy import TreeBuilder

from ..models import ChannelModel
from .file_selection import dataset_options, selected_dataset_model
from .array_options import DYNAMIC, get_array_options, selected_index
from ..io.metadata import file_model, select_channel
from ..importing.reload import valid_reload_object
from ..io.cache.artifacts import write_mask
from ..io.cache.generate import channel_cache_path
from ..nodes.geometry import ActiveGridPositions
from ..nodes.geometry.utilities._import_access import applied_settings, is_bound
from .preferences import addon_preferences
from .labelmask import restore_meshing, apply_meshing


MIXED_SETTINGS = "Imports use different scales or storage. Turn off Update Data or edit individual import nodes."


def reload_selection(holder, *, masks=None):
    """Read the panel's common file and applied data settings without opening any source."""
    from ..objects.multichannel import local_name
    from ..importing.reload import tree_imports
    from ..blender.modifiers import get_min_gn

    # Panel drawing must not instantiate wrappers that may assign object UUIDs.
    paths = set()
    settings = set()
    for obj in holder.children:
        if local_name(obj) is None:
            continue
        for node in tree_imports(get_min_gn(obj).node_group):
            if not is_bound(node):
                continue
            try:
                current = applied_settings(node)
            except KeyError as exc:
                raise ValueError(f"Missing import setting on {node.name}. Edit the import node directly.") from exc
            if masks is not None and current.mesh_resolution is not None:
                index = node.get("_MiN_recipe_channel", current.channel)
                masks[index] = current.mesher, tuple(current.mesh_parameters.items())
            paths.add(current.path)
            settings.add((current.cache_option, current.cache_path, current.resolution))
    if not paths:
        return None, None
    if len(paths) > 1:
        raise ValueError("The reload panel supports one source file. Edit individual import nodes or use Python.")
    path, = paths
    if not path or path.startswith("array://"):
        raise ValueError("This dataset has no reloadable file. Supply the array through Python.")
    if len(settings) != 1:
        return path, None
    common, = settings
    return path, common if common[0] is not None else None


def ensure_valid_reload_object(scene=None):
    scene = scene or bpy.context.scene
    try:
        reload_object = scene.MiN_reload
    except ReferenceError:
        scene.MiN_reload = None
        return None
    if reload_object is not None and not valid_reload_object(reload_object, scene=scene):
        scene.MiN_reload = None
        return None
    return reload_object


def update_reload(self, context):
    holder = ensure_valid_reload_object(self)
    if holder is None:
        return
    try:
        masks = {}
        source, settings = reload_selection(holder, masks=masks)
    except ValueError:
        # Keep the target selected so the panel can explain the ambiguity.
        return
    if not source:
        return
    if source != self.MiN_input_file:
        self.MiN_input_file = source
    if settings is None:
        return
    restore_meshing(self, masks.values())
    option, root, resolution = settings
    if option == "PATH" and root:
        self.MiN_cache_path = root
    # Reassigning the enum would also reset the selected scale.
    if self.MiN_cache_option != option:
        self.MiN_cache_option = option
    if self.MiN_array_options:
        scale = "DYNAMIC" if resolution == "dynamic" else str(resolution)
        if (scale != self.MiN_selected_array_option
                and any(item[0] == scale for item in get_array_options(self, context))):
            self.MiN_selected_array_option = scale


def parse_blender_ui():
    scn = bpy.context.scene
    ensure_valid_reload_object(scn)
    dataset = None
    masks = {}
    if scn.MiN_reload is not None:
        from ..dataset import Dataset

        path, settings = reload_selection(scn.MiN_reload, masks=masks)
        if path and settings is None and scn.MiN_update_data:
            raise ValueError(MIXED_SETTINGS)
        dataset = Dataset.from_holder(scn.MiN_reload)
    else:
        scn.MiN_update_data = True
        scn.MiN_update_settings = True

    channels = parse_channellist(existing_masks=masks)
    scene_model = file_model(
        scn.MiN_input_file, channels, addon_preferences(),
        cache_option=scn.MiN_cache_option, cache_path=scn.MiN_cache_path,
        dynamic_scale=scn.MiN_selected_array_option == DYNAMIC,
    )
    if (scn.MiN_update_data and scn.MiN_load_with_mask and scn.MiN_reload is not None
            and scene_model.cache_option != "IN_RAM"):
        infer_visibility_to_channel_data(dataset, scene_model)
    return scene_model


def infer_visibility(volume):
    """Read the default volume bundle for a masked file reload, restoring its output afterward."""
    nodes = volume.node_group.nodes
    links = volume.node_group.links
    output = nodes.get("Group Output")
    output_socket = output.inputs["Geometry"]

    original_socket = output_socket.links[0].from_socket
    with TreeBuilder.geometry(volume.node_group, arrange=None, split_inputs=False) as tree:
        active_points = ActiveGridPositions(grid_bundle=volume.bundle_socket)
        active_points.node.name = "[visibility] Active Grid Positions"
        active_points.node.location = (1300, -100)
        tree.link(active_points.o.points, output_socket)

    try:
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated_object = depsgraph.id_eval_get(volume.object)
        evaluated_geometry = evaluated_object.evaluated_geometry()
        point_cloud = evaluated_geometry.pointcloud
        indices = _read_vector_attribute(point_cloud, "ix").astype(int)
        if len(indices) == 0:
            return np.empty((0, 0, 0), dtype=bool)

        values = _read_boolean_attribute(point_cloud, "value")
        mask = np.zeros(tuple(indices.max(axis=0) + 1), dtype=bool)
        mask[tuple(indices.T)] = values
        return mask
    finally:
        links.new(original_socket, output_socket)
        nodes.remove(active_points.node)


def _read_vector_attribute(point_cloud, name):
    point_count = len(point_cloud.attributes["position"].data)
    if point_count == 0:
        return np.empty((0, 3), dtype=float)

    values = np.empty(point_count * 3, dtype=float)
    point_cloud.attributes[name].data.foreach_get("vector", values)
    return values.reshape((-1, 3))


def _read_boolean_attribute(point_cloud, name):
    values = np.empty(len(point_cloud.attributes["position"].data), dtype=bool)
    point_cloud.attributes[name].data.foreach_get("value", values)
    return values


def infer_visibility_to_channel_data(dataset, dataset_model):
    if not dataset.volume.exists:
        return
    mask = infer_visibility(dataset.volume)
    for channel in dataset_model.channels:
        cache = channel_cache_path(dataset_model.cache_option, dataset_model.cache_path, channel.source.source)
        channel.source.mask_path, channel.source._mask_cache = write_mask(cache, mask)
        channel.force_remaking_files = True

# ----------------------------------------------------------------
# --- Channel Model Construction --------------------------------
# ----------------------------------------------------------------

def parse_channellist(*, existing_masks=()) -> list[ChannelModel]:
    channel_models = []
    scn = bpy.context.scene
    if not scn.MiN_update_data and scn.MiN_reload is not None:
        # Reuse cached metadata. A settings reload needs neither a writable
        # cache location nor a fresh connection to the source.
        model = selected_dataset_model(cached_only=True)
        if model is None:
            raise ValueError("No cached channel metadata. Select the input again before updating settings.")
        return [model.channels[ch.ix].model_copy(update={"viz": ch.to_channelviz()})
                for ch in scn.MiN_channelList]

    spacing = (scn.MiN_x_size, scn.MiN_y_size, scn.MiN_z_size)
    displayed = scn.get("_MiN_displayed_spacing", (None,) * 3)
    shared_data = {
        "pixel_size": tuple(size if size != old else None for size, old in zip(spacing, displayed)),
        "frame_start": scn.MiN_load_start_frame,
        "frame_end": scn.MiN_load_end_frame,
    }
    if scn.MiN_unit != scn.get("_MiN_displayed_unit"):
        shared_data["unit"] = scn.MiN_unit
    options = dataset_options()
    index = selected_index(scn, len(options))
    for ch_desc in scn.MiN_channelList:
        channel = select_channel(
            options, index, ch_desc.ix, cache_option=scn.MiN_cache_option,
            axes_order=scn.MiN_axes_order, **shared_data,
        )
        channel.viz = ch_desc.to_channelviz()
        apply_meshing(scn, channel.viz, existing_masks)
        channel.source = channel.source.model_copy(update={"name": channel.name})
        channel.force_remaking_files = scn.MiN_remake
        channel_models.append(channel)
    return channel_models


def get_cache_dir():
    scn = bpy.context.scene
    return channel_cache_path(scn.MiN_cache_option, scn.MiN_cache_path, scn.MiN_input_file)
