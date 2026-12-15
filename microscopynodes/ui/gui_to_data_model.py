import bpy
import numpy as np
import tempfile
from pathlib import Path

from ..handle_blender_structs.dependent_props import ensure_valid_reload_object
from ..file_to_array import selected_array_option, channel_data_model
from .preferences import addon_preferences

from typing import List
from ..data_model import DatasetModel, ChannelModel

def parse_blender_ui():
    scn = bpy.context.scene
    ensure_valid_reload_object(scn)
    if scn.MiN_reload is None:
        scn.MiN_update_data = True
        scn.MiN_update_settings = True

    if addon_preferences().cache_option == "IN_RAM" and scn.MiN_reload is not None:
        raise ValueError("Clear Reload before starting an In RAM import")
    channels = parse_channellist()
    name = Path(scn.MiN_input_file).name

    # Build DatasetModel
    scene_model = DatasetModel(
        name=name,
        channels=channels,
        slice_cube_mode=addon_preferences().slice_cube_mode,
    )
    if scn.MiN_load_with_mask and scn.MiN_reload is not None:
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
    shared_data = {
        "unit": scn.MiN_unit,
        "pixel_size": parse_pixel_size_values(),
        "frame_start": scn.MiN_load_start_frame,
        "frame_end": scn.MiN_load_end_frame,
    }
    for ch_desc in bpy.context.scene.MiN_channelList:
        viz = ch_desc.to_channelviz()
        channel_models.append(ChannelModel(
            cache_path=get_cache_dir(),
            data=channel_data_model(viz.ix, bpy.context.scene.MiN_axes_order, **shared_data),
            viz=viz,
        ))
    return channel_models



def get_cache_dir():
    if addon_preferences().cache_option == "IN_RAM":
        return ""
    if addon_preferences().cache_option == 'TEMPORARY':
        path = tempfile.gettempdir()
    if addon_preferences().cache_option == 'PATH':
        path = addon_preferences().cache_path
    if addon_preferences().cache_option == 'WITH_PROJECT':
        path = bpy.path.abspath('//')
        if not path:
            raise ValueError("Save the .blend file before using With Project storage.")
    return str(Path(path) / hash_path(bpy.context.scene.MiN_input_file))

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
