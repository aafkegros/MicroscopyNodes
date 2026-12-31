"""Scene and window manager properties used by the dataset panel and import operators."""

from pathlib import Path

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from ..blender.constants import CACHE_OPTIONS, LABEL_MESHERS
from ..blender.scene_scale import register_import_scale_property, update_import_scale
from ..importing.reload import poll_holder
from .array_options import ArrayOption, default_scale, get_array_options
from .channels import ChannelDescriptor, set_channels
from .file_selection import change_array_option, change_channel_ax, change_path
from .settings import update_reload


_selection_owner = object()


def _follow_active_object():
    """Follow dataset selections without resetting pending edits within a holder."""
    context = bpy.context
    if context.window_manager.MiN_load_running or context.view_layer is None:
        return
    scene = context.scene
    obj = context.view_layer.objects.active
    if obj is None or not obj.select_get(view_layer=context.view_layer):
        return
    while obj is not None:
        if obj == scene.MiN_reload:
            return
        if poll_holder(scene, obj):
            scene.MiN_reload = obj
            return
        obj = obj.parent


@bpy.app.handlers.persistent
def _subscribe_selection(_file=None):
    # Blender clears message bus subscriptions when opening a file.
    bpy.msgbus.clear_by_owner(_selection_owner)
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.LayerObjects, "active"),
        owner=_selection_owner,
        args=(),
        notify=_follow_active_object,
    )


def update_load_with_mask(scene, context):
    if scene.MiN_load_with_mask:
        scene.MiN_update_settings = False


def get_ui_xy_size(scene):
    return scene.MiN_x_size


def set_ui_xy_size(scene, value):
    scene.MiN_x_size = value
    scene.MiN_y_size = value


def change_storage(scene, context):
    if scene.MiN_array_options:
        scene.MiN_selected_array_option = default_scale(scene)


def register_scene_props():
    bpy.types.Scene.MiN_remake = BoolProperty(
        name="MiN_remake", description="Force remaking vdb files", default=False
    )

    register_import_scale_property(bpy.types.Scene)
    bpy.types.Scene.MiN_import_loc = EnumProperty(
        name="Import location",
        items=[
            (
                "XY_CENTER",
                "XY Center",
                "Center the transformed bounds in XY and place the bottom at Z = 0",
                "",
                0,
            ),
            ("XYZ_CENTER", "XYZ Center", "Center volume in XYZ", "", 1),
            ("ZERO", "Origin", "Preserve source coordinates relative to the world origin", "", 2),
        ],
        description="Defines the coordinate translation after import",
        default="ZERO",
        update=update_import_scale,
    )

    bpy.types.Scene.MiN_load_start_frame = IntProperty(
        name="",
        description="First timeframe to be loaded",
        default=0,
        min=0,
        soft_max=10000,
    )

    bpy.types.Scene.MiN_load_end_frame = IntProperty(
        name="",
        description="Last timeframe to be loaded.",
        default=0,
        soft_max=10000,
        min=0,
    )

    bpy.types.Scene.MiN_overwrite_background_color = BoolProperty(
        name="On load: overwrite background color",
        description="Sets background to white if any non-emissive channels are loaded - sets to black if only emissive channels are loaded",
        default=True,
    )

    bpy.types.Scene.MiN_overwrite_render_settings = BoolProperty(
        name="On load: overwrite render settings",
        description="Sets render settings to Microscopy Nodes defaults, to ensure relatively responsive large volume rendering.",
        default=True,
    )

    bpy.types.Scene.MiN_x_size = FloatProperty(
        name="", description="Physical pixel size along X", default=1.0
    )

    bpy.types.Scene.MiN_y_size = FloatProperty(
        name="", description="Physical pixel size along Y", default=1.0
    )

    bpy.types.Scene.MiN_ui_xy_size = FloatProperty(
        name="",
        description="Physical pixel size along both X and Y",
        options={"SKIP_SAVE"},
        get=get_ui_xy_size,
        set=set_ui_xy_size,
    )

    bpy.types.Scene.MiN_z_size = FloatProperty(
        name="",
        description="z physical pixel size in micrometer (only 2 digits may show up, but it is accurate to 6 digits)",
        default=1.0,
    )

    bpy.types.Scene.MiN_unit = EnumProperty(
        name="",
        items=[
            ("ANGSTROM", "Å", "Ångström, 0.1 nanometer", "", 0),
            ("NANOMETER", "nm", "Nanometer", "", 1),
            ("MICROMETER", "µm", "Micrometer", "", 2),
            ("MILLIMETER", "mm", "Millimeter", "", 3),
            ("METER", "m", "Meter", "", 4),
        ],
        description="Unit of pixel sizes",
        default="MICROMETER",
    )

    bpy.types.Scene.MiN_ch_names = StringProperty(  # | separated list of channel names from file
        name="",
    )

    # necessary to make uilist work
    bpy.types.Scene.MiN_ch_index = IntProperty(
        name="",
    )

    bpy.types.Scene.MiN_enable_ui = BoolProperty(
        name="",
        default=False,
    )

    bpy.types.WindowManager.MiN_load_running = BoolProperty(
        name="",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    bpy.types.WindowManager.MiN_cancel_load_requested = BoolProperty(
        name="",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    bpy.types.Scene.MiN_update_data = BoolProperty(
        name="",
        description="Replace data, resolution and storage on this holder, including RAM streams",
        default=True,
    )

    bpy.types.Scene.MiN_update_settings = BoolProperty(
        name="",
        description="Update microscopy nodes channel settings, reapplies import transforms, so will move your data.",
        default=True,
    )

    bpy.types.Scene.MiN_load_with_mask = BoolProperty(
        name="",
        description="Reload only volume voxels remaining after spatial masking, such as the slice cube. Useful for loading a selected region of datasets larger than RAM. Shader visibility is ignored; label masks and surfaces are not yet supported",
        default=False,
        update=update_load_with_mask,
    )

    def edit_meshing(scene, context):
        scene.MiN_label_override = True

    bpy.types.Scene.MiN_label_override = BoolProperty(options={"HIDDEN"})
    bpy.types.Scene.MiN_label_mesher = EnumProperty(name="Labelmasking", items=LABEL_MESHERS, update=edit_meshing)
    bpy.types.Scene.MiN_label_adaptivity = FloatProperty(name="Adaptivity", min=0, max=1, update=edit_meshing)
    bpy.types.Scene.MiN_label_reduction_factor = IntProperty(name="Reduction Factor", min=0, update=edit_meshing)
    bpy.types.Scene.MiN_label_max_error = FloatProperty(
        name="Max Error", min=0, description="Maximum error in sampled voxels", update=edit_meshing)
    bpy.types.Scene.MiN_ram_status = StringProperty(options={"SKIP_SAVE"})
    bpy.types.Scene.MiN_progress_str = StringProperty(
        name="",
        description="current process in load",
        default="",
    )

    bpy.types.Scene.MiN_cache_path = StringProperty(
        name="Cache directory",
        default=str(Path.home() / ".microscopynodes"),
        subtype="DIR_PATH",
    )
    bpy.types.Scene.MiN_cache_option = EnumProperty(
        name="Data storage",
        items=CACHE_OPTIONS,
        description="Choose file storage or session-only RAM streaming",
        default="IN_RAM",
        update=change_storage,
    )

    bpy.types.Scene.MiN_input_file = StringProperty(
        name="",
        description="image path, either to tif file, zarr root folder or zarr URL",
        update=change_path,
        options={"TEXTEDIT_UPDATE"},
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
        description="Select a dataset holder or one of its objects to set the reload target. "
                    "Reload to replace cached files, change resolution or update channel settings",
        type=bpy.types.Object,
        poll=poll_holder,
        update=update_reload,
    )
    bpy.types.Scene.MiN_array_options = CollectionProperty(type=ArrayOption)
    bpy.types.Scene.MiN_channelList = CollectionProperty(type=ChannelDescriptor)
    _subscribe_selection()
    if _subscribe_selection not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_subscribe_selection)


def unregister_scene_props():
    bpy.msgbus.clear_by_owner(_selection_owner)
    if _subscribe_selection in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_subscribe_selection)
    for prop in (
        "MiN_label_override", "MiN_label_mesher", "MiN_label_adaptivity",
        "MiN_label_reduction_factor", "MiN_label_max_error",
        "MiN_array_options",
        "MiN_channelList",
        "MiN_cache_option",
        "MiN_cache_path",
        "MiN_input_file",
        "MiN_axes_order",
        "MiN_selected_array_option",
        "MiN_channel_nr",
        "MiN_reload",
        "MiN_remake",
        "MiN_import_scale",
        "MiN_import_loc",
        "MiN_load_start_frame",
        "MiN_load_end_frame",
        "MiN_overwrite_background_color",
        "MiN_overwrite_render_settings",
        "MiN_x_size",
        "MiN_y_size",
        "MiN_ui_xy_size",
        "MiN_z_size",
        "MiN_unit",
        "MiN_ch_names",
        "MiN_ch_index",
        "MiN_enable_ui",
        "MiN_update_data",
        "MiN_update_settings",
        "MiN_load_with_mask",
        "MiN_progress_str",
        "MiN_ram_status",
    ):
        try:
            delattr(bpy.types.Scene, prop)
        except AttributeError:
            pass
    for prop in ("MiN_load_running", "MiN_cancel_load_requested"):
        try:
            delattr(bpy.types.WindowManager, prop)
        except AttributeError:
            pass
