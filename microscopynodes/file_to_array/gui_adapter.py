import bpy

from .arrayoptions import DYNAMIC, default_scale, selected_array_option, selected_index
from .rescaling import with_default_rescalings
from .sources import Hdf5Loader, MrcLoader, Nd2Loader, get_loader
from ..handle_blender_structs.progress_handling import log
from ..handle_blender_structs.units import unit_name

_ACTIVE_OPTIONS = {}
ISSUE_URL = "https://github.com/aafkegros/MicroscopyNodes/issues/new"
EXPERIMENTAL_NOTICE = (
    "Support for this file format is experimental. Please open a GitHub issue "
    "and include an example file or a link to one. " + ISSUE_URL
)


def load_error_message(path, error):
    if isinstance(get_loader(path), (MrcLoader, Hdf5Loader, Nd2Loader)):
        return f"{error}\n{EXPERIMENTAL_NOTICE}"
    return str(error)


def _is_syncing_path(scene):
    return bool(scene.get("_MiN_syncing_input_file", False))


def dataset_options(path=None, axes_order=None, refresh=False, metadata=None):
    path = str(path or bpy.context.scene.MiN_input_file)
    cache_key = (path, axes_order)
    if not refresh and cache_key in _ACTIVE_OPTIONS:
        return _ACTIVE_OPTIONS[cache_key]
    loader = get_loader(path)
    if loader is None:
        return []
    return with_default_rescalings(loader.native_options(path, axes_order=axes_order, metadata=metadata))


def selected_dataset_model(*, cached_only=False):
    if cached_only:
        options = _ACTIVE_OPTIONS.get((bpy.context.scene.MiN_input_file, None))
    else:
        options = dataset_options()
    if not options:
        return None
    return options[selected_index(bpy.context.scene, len(options))]


def change_path(self, context):
    from ..ui.preferences import addon_preferences

    scn = context.scene
    _ACTIVE_OPTIONS.clear()
    # Keep an explicit reload target while changing the source. Clearing the
    # path or the Reload field starts an independent import.
    if not scn.MiN_input_file.strip():
        scn.property_unset("MiN_reload")
    previous = {ch.ix: ch.to_channelviz() for ch in scn.MiN_channelList} if scn.MiN_reload else {}
    scn["_MiN_syncing_input_file"] = True
    try:
        scn.MiN_channel_nr = 0
        scn.MiN_enable_ui = False
        scn.property_unset("MiN_x_size")
        scn.property_unset("MiN_y_size")
        scn.property_unset("MiN_z_size")
        scn.property_unset("MiN_axes_order")
        scn.property_unset("MiN_load_start_frame")
        scn.property_unset("MiN_load_end_frame")
        scn.property_unset("MiN_selected_array_option")
        scn.property_unset("MiN_ch_names")
        scn.MiN_array_options.clear()
        log("")
        try:
            path = scn.MiN_input_file
            loader = get_loader(path)
            if loader is None:
                return
            # Keep source metadata editable even if model validation fails.
            metadata = loader.metadata(path)
            scn.MiN_axes_order = metadata["axes_order"]
            options = dataset_options(path, metadata=metadata)
        except Exception as e:
            print(e)
            log(load_error_message(scn.MiN_input_file, f"Error loading file: {e}"))
            return
        if not options:
            return

        apply_import_defaults(options, addon_preferences(context))
        for model in options:
            for channel in model.channels:
                if channel.data.ix in previous:
                    channel.viz = previous[channel.data.ix].model_copy(update={"name": channel.viz.name})
        _fill_array_options(options, scn)
        scn.MiN_selected_array_option = default_scale(scn)
        selected = options[selected_index(scn, len(options))]
        _set_active_options(scn.MiN_input_file, _source_axes_order(selected), options)
        _apply_dataset_to_scene(selected, scn)
        scn.MiN_enable_ui = True
    finally:
        scn["_MiN_syncing_input_file"] = False


def change_array_option(self, context):
    if _is_syncing_path(context.scene):
        return

    dataset_model = selected_dataset_model()
    if dataset_model is not None:
        if context.scene.MiN_enable_ui:
            _overwrite_channel_viz_from_scene(dataset_model, context.scene)
        axes_order = context.scene.MiN_axes_order or None
        context.scene["_MiN_syncing_input_file"] = True
        try:
            _apply_dataset_to_scene(dataset_model, context.scene, axes_order_override=axes_order, keep_range=True)
        finally:
            context.scene["_MiN_syncing_input_file"] = False


def channel_data_model(ch_ix, axes_order=None, *, pixel_size=None, **data_kwargs):
    dataset_model = selected_dataset_model()
    if dataset_model is None:
        return None
    channel_data = dataset_model.channels[ch_ix].data
    data = channel_data.model_dump(by_alias=True)
    data.update(data_kwargs)
    if pixel_size is not None:
        for axis, size in enumerate(pixel_size):
            data["affine"][axis][axis] = float(size)
    if axes_order is not None:
        data["axes_order"] = axes_order.replace("c", "")
        data["source_axes_order"] = axes_order
    cache = channel_data._source_array_cache if data["source_axes_order"] == channel_data.source_axes_order else None
    result = type(channel_data).model_validate(data, context={"source_array": cache})
    if cache is not None:
        result._source_chunk_bytes = channel_data._source_chunk_bytes
    return result


def channel_data(ch_ix, axes_order=None):
    return channel_data_model(ch_ix, axes_order).data


def load_array(ch_dicts):
    return None


def change_channel_ax(self, context):
    from ..ui.preferences import addon_preferences

    scn = context.scene
    if _is_syncing_path(scn):
        return

    scn["_MiN_syncing_input_file"] = True
    try:
        was_valid = scn.MiN_enable_ui
        scn.MiN_enable_ui = False
        try:
            options = dataset_options(
                scn.MiN_input_file,
                axes_order=scn.MiN_axes_order,
                refresh=True,
            )
            if not options:
                return
            apply_import_defaults(options, addon_preferences(context))
            if was_valid:
                for dataset_model in options:
                    _overwrite_channel_viz_from_scene(dataset_model, scn)
            dynamic = scn.MiN_selected_array_option == DYNAMIC
            selected_ix = selected_index(scn, len(options))
            _fill_array_options(options, scn, axes_order_override=scn.MiN_axes_order)
            scn.MiN_selected_array_option = DYNAMIC if dynamic else str(selected_ix)
            _set_active_options(scn.MiN_input_file, scn.MiN_axes_order, options)
            _apply_dataset_to_scene(
                options[selected_ix], scn, axes_order_override=scn.MiN_axes_order,
            )
        except Exception as e:
            print(e)
            log(load_error_message(scn.MiN_input_file, f"Error loading file: {e}"))
            return
        scn.MiN_enable_ui = True
        log("")
    finally:
        scn["_MiN_syncing_input_file"] = False


def arr_shape():
    option = selected_array_option()
    return option.shape() if option is not None else []


def _fill_array_options(options, scene, axes_order_override=None):
    scene.MiN_array_options.clear()
    for ix, dataset_model in enumerate(options):
        option = scene.MiN_array_options.add()
        axes_order = axes_order_override or _source_axes_order(dataset_model)
        option.from_dataset(dataset_model, identifier=ix, axes_order=axes_order)


def apply_import_defaults(dataset_models, preferences):
    defaults = [channel.to_channelviz() for channel in preferences.channels]
    for dataset_model in dataset_models:
        dataset_model.apply_viz_defaults(defaults)


def _apply_dataset_to_scene(dataset_model, scene, axes_order_override=None, *, keep_range=False):
    channel_data = dataset_model.channels[0].data
    axes_order = axes_order_override or _source_axes_order(dataset_model)
    selected = selected_array_option()

    scene["_MiN_channel_axis_ix"] = _channel_axis_ix(axes_order)
    scene.MiN_axes_order = axes_order
    scene.MiN_x_size, scene.MiN_y_size, scene.MiN_z_size = channel_data.affine_matrix.diagonal()[:3]
    scene.MiN_unit = unit_name(channel_data.unit)
    scene.MiN_channel_nr = len(dataset_model.channels)

    t_max = max(selected.len_axis('t') - 1, 0) if selected is not None else 0
    scene.MiN_load_start_frame = min(scene.MiN_load_start_frame, t_max) if keep_range else 0
    scene.MiN_load_end_frame = min(scene.MiN_load_end_frame, t_max) if keep_range else t_max

    _fill_channel_list(dataset_model, scene)


def _fill_channel_list(dataset_model, scene):
    scene.MiN_channelList.clear()
    for channel_model in dataset_model.channels:
        channel = scene.MiN_channelList.add()
        channel.from_channelviz(channel_model.viz)


def _overwrite_channel_viz_from_scene(dataset_model, scene):
    current_viz = {
        channel.ix: channel.to_channelviz()
        for channel in scene.MiN_channelList
    }
    for channel_model in dataset_model.channels:
        viz = current_viz.get(channel_model.data.ix)
        if viz is not None:
            # Deep-copying cmap loses its name and categorical interpolation.
            channel_model.viz = viz.model_copy()


def _source_axes_order(dataset_model):
    channel_data = dataset_model.channels[0].data
    if channel_data.source_axes_order:
        return channel_data.source_axes_order
    data_axes = channel_data.axes_order
    if len(dataset_model.channels) == 1:
        return data_axes
    return "c" + data_axes


def _channel_axis_ix(axes_order):
    return axes_order.find("c") if axes_order else -1


def _set_active_options(path, axes_order, options):
    # The panel requests the current source, the RAM reader also supplies axes.
    _ACTIVE_OPTIONS.clear()
    _ACTIVE_OPTIONS[(str(path), None)] = options
    _ACTIVE_OPTIONS[(str(path), axes_order)] = options
