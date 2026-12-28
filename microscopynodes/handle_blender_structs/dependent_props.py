from pathlib import Path

import bpy
from bpy.props import EnumProperty, IntProperty, PointerProperty, StringProperty

from ..ui.array_options import get_array_options
from ..ui.file_selection import (
    change_array_option,
    change_channel_ax,
    change_path,
)
from ..ui.channel_list import set_channels
from ..blender.constants import CACHE_OPTIONS


def poll_holder(self, object):
    from ..blender.modifiers import get_min_gn

    try:
        if object is None:
            return False
        if "_MiN_dataset_input_scale" not in object:
            # Empty API holders have no calibrated data yet.
            if "_MiN_cache_option" not in object or "[Microscopy Nodes holder]" not in object.modifiers:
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
    from ..ui.gui_to_data_model import reload_selection

    holder = ensure_valid_reload_object(self)
    if holder is None:
        return
    try:
        source, settings = reload_selection(holder)
    except ValueError:
        # Keep the target selected so the panel can explain the ambiguity.
        return
    if not source:
        return
    if source != self.MiN_input_file:
        self.MiN_input_file = source
    if settings is None:
        return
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


def change_storage(scene, context):
    from ..ui.array_options import default_scale

    if scene.MiN_array_options:
        scene.MiN_selected_array_option = default_scale(scene)


def register_scene_props():
    bpy.types.Scene.MiN_cache_path = StringProperty(
        name="Cache directory",
        default=str(Path.home() / ".microscopynodes"),
        subtype="DIR_PATH",
    )
    bpy.types.Scene.MiN_cache_option = EnumProperty(
        name = "Data storage",
        items=CACHE_OPTIONS,
        description="Choose file storage or session-only RAM streaming",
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


def unregister_scene_props():
    for prop in (
        "MiN_cache_option",
        "MiN_cache_path",
        "MiN_input_file",
        "MiN_axes_order",
        "MiN_selected_array_option",
        "MiN_channel_nr",
        "MiN_reload",
    ):
        try:
            delattr(bpy.types.Scene, prop)
        except AttributeError:
            pass
