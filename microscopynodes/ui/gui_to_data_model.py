import bpy
import numpy as np
import tempfile
from pathlib import Path

from ..handle_blender_structs.dependent_props import ensure_valid_reload_object
from ..file_to_array import selected_array_option, channel_data_model
from ..file_to_array.arrayoptions import DYNAMIC
from .preferences import addon_preferences

from typing import List
from ..data_model import DatasetModel, ChannelModel

def parse_blender_ui():
    scn = bpy.context.scene
    ensure_valid_reload_object(scn)
    if scn.MiN_reload is None:
        scn.MiN_update_data = True
        scn.MiN_update_settings = True

    channels = parse_channellist()
    name = Path(scn.MiN_input_file).name

    # Build DatasetModel
    scene_model = DatasetModel(
        name=name,
        cache_option=scn.MiN_cache_option,
        dynamic_scale=scn.MiN_selected_array_option == DYNAMIC,
        cache_path=scn.MiN_cache_path if scn.MiN_cache_option == "PATH" else "",
        channels=channels,
        slice_cube_mode=addon_preferences().slice_cube_mode,
    )
    if (scn.MiN_update_data and scn.MiN_load_with_mask and scn.MiN_reload is not None
            and scene_model.cache_option != "IN_RAM"):
        from ..blender_state import Dataset

        infer_visibility_to_channel_data(
            Dataset(holder=scn.MiN_reload),
            scene_model,
        )
    return scene_model


def infer_visibility_to_channel_data(dataset, dataset_model):
    if dataset.volume is None:
        return
    mask = dataset.volume.infer_visibility()
    for channel in dataset_model.channels:
        channel.store_mask(mask)
        channel.force_remaking_files = True

# ----------------------------------------------------------------
# --- Channel Model Construction --------------------------------
# ----------------------------------------------------------------

def parse_channellist() -> List[ChannelModel]:
    channel_models = []
    scn = bpy.context.scene
    if not scn.MiN_update_data and scn.MiN_reload is not None:
        # Reuse cached metadata. A settings reload needs neither a writable
        # cache location nor a fresh connection to the source.
        from ..file_to_array import selected_dataset_model
        model = selected_dataset_model()
        return [model.channels[ch.ix].model_copy(update={"viz": ch.to_channelviz()})
                for ch in scn.MiN_channelList]

    shared_data = {
        "unit": scn.MiN_unit,
        "pixel_size": parse_pixel_size_values(),
        "frame_start": scn.MiN_load_start_frame,
        "frame_end": scn.MiN_load_end_frame,
    }
    cache_dir = get_cache_dir()
    for ch_desc in scn.MiN_channelList:
        viz = ch_desc.to_channelviz()
        channel_models.append(ChannelModel(
            cache_path=cache_dir,
            force_remaking_files=scn.MiN_remake,
            data=channel_data_model(viz.ix, bpy.context.scene.MiN_axes_order, **shared_data),
            viz=viz,
        ))
    return channel_models



def get_cache_dir():
    scn = bpy.context.scene
    if scn.MiN_cache_option == "IN_RAM":
        return ""
    if scn.MiN_cache_option == 'TEMPORARY':
        path = tempfile.gettempdir()
    if scn.MiN_cache_option == 'PATH':
        path = bpy.path.abspath(scn.MiN_cache_path)
    if scn.MiN_cache_option == 'WITH_PROJECT':
        path = bpy.path.abspath('//')
        if not path:
            raise ValueError("Save the .blend file before using With Project storage.")
    return str(Path(path) / hash_path(scn.MiN_input_file))

def hash_path(path):
    import hashlib
    h = hashlib.sha1(path.encode()).digest()
    return str(int.from_bytes(h[:4], "big") % 10**8)


# ----------------------------------------------------------------
# --- Parsing helpers --------------------------------------------
# ----------------------------------------------------------------


def parse_pixel_size_values():
    scn = bpy.context.scene
    pixel_size = np.array([scn.MiN_x_size, scn.MiN_y_size, scn.MiN_z_size])
    if not bpy.context.scene.MiN_pixel_sizes_are_rescaled:
        pixel_size *= selected_array_option().scale()
    return pixel_size
