from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty

from ..file_to_array import (
    change_array_option,
    change_channel_ax,
    change_path,
    get_array_options,
    selected_array_option,
)
from ..ui.channel_list import set_channels


def poll_holder(self, object):
    from .node_handling import get_min_gn

    try:
        if object is None:
            return False
        if "_MiN_dataset_input_scale" not in object:
            return False
        scene = self if isinstance(self, bpy.types.Scene) else bpy.context.scene
        if scene.objects.get(object.name) != object:
            return False
        return any(get_min_gn(child) is not None for child in object.children)
    except (ReferenceError, AttributeError, TypeError):
        return False


def valid_reload_object(object, scene=None):
    try:
        scene = scene or bpy.context.scene
        return (
            object is not None
            and bpy.data.objects.get(object.name) == object
            and scene.objects.get(object.name) == object
            and poll_holder(scene, object)
        )
    except (ReferenceError, AttributeError, TypeError):
        return False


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
    if holder is None or "_MiN_cache_option" not in holder:
        return
    option = holder["_MiN_cache_option"]
    if option == "PATH":
        self.MiN_cache_path = holder["_MiN_cache_path"]
    # Reassigning the enum would also reset the selected scale.
    if self.MiN_cache_option != option:
        self.MiN_cache_option = option
    source = holder.get("_MiN_source")
    if source and source != self.MiN_input_file:
        self.MiN_input_file = source
    scale = holder.get("_MiN_scale")
    if (scale and self.MiN_array_options and scale != self.MiN_selected_array_option
            and any(item[0] == scale for item in get_array_options(self, context))):
        self.MiN_selected_array_option = scale


def change_storage(scene, context):
    from ..file_to_array.arrayoptions import default_scale

    if scene.MiN_array_options:
        scene.MiN_selected_array_option = default_scale(scene)


def switch_pixel_size(scene, context):
    option = selected_array_option()
    if option is None:
        return

    x_factor, y_factor, z_factor = option.scale()
    if not scene.MiN_pixel_sizes_are_rescaled:
        x_factor, y_factor, z_factor = 1 / x_factor, 1 / y_factor, 1 / z_factor
    scene.MiN_x_size *= x_factor
    scene.MiN_y_size *= y_factor
    scene.MiN_z_size *= z_factor


def register_scene_props():
    bpy.types.Scene.MiN_cache_path = StringProperty(
        name="Cache directory",
        default=str(Path.home() / ".microscopynodes"),
        subtype="DIR_PATH",
    )
    bpy.types.Scene.MiN_cache_option = EnumProperty(
        name = "Data storage",
        items=[
            ("IN_RAM", "Cache in RAM", "Stream visible Dask blocks for volumes and surfaces without creating files", "CON_TRANSFORM_CACHE", 3),
            ("TEMPORARY", "Cache in temporary files", "See the temporary folder in Add-on Preferences", "FILE_HIDDEN", 0),
            ("PATH", "Cache at Path", "Choose where to store the cache files", "FILE_NEW", 1),
            ("WITH_PROJECT", "Cache with Blender project", "Store the cache beside the saved .blend file", "FILE_NEW", 2),
        ],
        description="Choose file storage or a session-only in-memory preview",
        default='IN_RAM',
        update=change_storage,
    )

    bpy.types.Scene.MiN_input_file = StringProperty(
        name="",
        description="image path, either to tif file, zarr root folder or zarr URL",
        update=change_path,
        options={'TEXTEDIT_UPDATE'},
        default="",
        maxlen=1024,
    )
    bpy.types.Scene.MiN_axes_order = StringProperty(
        name="",
        description="axes order (out of tzcyx)",
        default="",
        update=change_channel_ax,
        maxlen=6,
    )
    bpy.types.Scene.MiN_selected_array_option = EnumProperty(
        name="",
        description="Select the imported array or transform",
        items=get_array_options,
        update=change_array_option,
    )
    bpy.types.Scene.MiN_channel_nr = IntProperty(
        name="",
        default=0,
        update=set_channels,
    )
    bpy.types.Scene.MiN_reload = PointerProperty(
        name="",
        description="Reload data of Microscopy Nodes object.\nCan be used to replace deleted (temp) files, change resolution, or channel settings.\nUsage: Point to previously loaded microscopy data.",
        type=bpy.types.Object,
        poll=poll_holder,
        update=update_reload,
    )
    bpy.types.Scene.MiN_pixel_sizes_are_rescaled = BoolProperty(
        name="Show rescaled pixel size.",
        default=False,
        update=switch_pixel_size,
    )


def unregister_scene_props():
    for prop in (
        "MiN_cache_option",
        "MiN_cache_path",
        "MiN_input_file",
        "MiN_axes_order",
        "MiN_selected_array_option",
        "MiN_channel_nr",
        "MiN_reload",
        "MiN_pixel_sizes_are_rescaled",
    ):
        try:
            delattr(bpy.types.Scene, prop)
        except AttributeError:
            pass
