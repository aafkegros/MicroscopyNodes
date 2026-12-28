import bpy
from bpy.props import (StringProperty, FloatProperty,
                        PointerProperty, IntProperty,
                        BoolProperty, EnumProperty
                        )

import platform
import tempfile

from ..blender.constants import min_keys
from ..blender.scene_scale import register_import_scale_property, update_import_scale


def update_load_with_mask(scene, context):
    if scene.MiN_load_with_mask:
        scene.MiN_update_settings = False


def get_ui_xy_size(scene):
    return scene.MiN_x_size


def set_ui_xy_size(scene, value):
    scene.MiN_x_size = value
    scene.MiN_y_size = value


def register_scene_props():
    bpy.types.Scene.MiN_remake = bpy.props.BoolProperty(
    name = "MiN_remake", 
    description = "Force remaking vdb files",
    default = False
    )

    register_import_scale_property(bpy.types.Scene)
    bpy.types.Scene.MiN_import_loc = EnumProperty(
        name="Import location",
        items=[
            ("XY_CENTER", "XY Center", "Center the transformed bounds in XY and place the bottom at Z = 0", "", 0),
            ("XYZ_CENTER", "XYZ Center", "Center volume in XYZ", "", 1),
            ("ZERO", "Origin", "Preserve source coordinates relative to the world origin", "", 2),
        ],
        description="Defines the coordinate translation after import",
        default="ZERO",
        update=update_import_scale,
    )

    bpy.types.Scene.MiN_load_start_frame = bpy.props.IntProperty(
    name = "",
    description = "First timeframe to be loaded",
    default = 0,
    min=0,
    soft_max=10000,
    )

    bpy.types.Scene.MiN_load_end_frame = bpy.props.IntProperty(
    name = "", 
    description = "Last timeframe to be loaded.",
    default = 0,
    soft_max=10000,
    min=0,
    )

    bpy.types.Scene.MiN_overwrite_background_color = bpy.props.BoolProperty(
    name = "On load: overwrite background color",
    description = "Sets background to white if any non-emissive channels are loaded - sets to black if only emissive channels are loaded",
    default = True
)

    bpy.types.Scene.MiN_overwrite_render_settings = bpy.props.BoolProperty(
    name = "On load: overwrite render settings",
    description = "Sets render settings to Microscopy Nodes defaults, to ensure relatively responsive large volume rendering.",
    default = True
)


    bpy.types.Scene.MiN_x_size = FloatProperty(
        name="",
        description="Physical pixel size along X",
        default=1.0)

    bpy.types.Scene.MiN_y_size = FloatProperty(
        name="",
        description="Physical pixel size along Y",
        default=1.0)

    bpy.types.Scene.MiN_ui_xy_size = FloatProperty(
        name="",
        description="Physical pixel size along both X and Y",
        options={'SKIP_SAVE'},
        get=get_ui_xy_size,
        set=set_ui_xy_size)

    bpy.types.Scene.MiN_z_size = FloatProperty(
        name="",
        description="z physical pixel size in micrometer (only 2 digits may show up, but it is accurate to 6 digits)",
        default=1.0)

    bpy.types.Scene.MiN_unit = EnumProperty(
        name = '',
        items=[
            ("ANGSTROM", "Å","Ångström, 0.1 nanometer" ,"", 0),
            ("NANOMETER", "nm","Nanometer" ,"", 1),
            ("MICROMETER", "µm","Micrometer" ,"", 2),
            ("MILLIMETER", "mm","Millimeter" ,"", 3),
            ("METER", "m","Meter" ,"", 4),
        ], 
        description= "Unit of pixel sizes",
        default="MICROMETER",
    )

    bpy.types.Scene.MiN_ch_names = StringProperty( # | separated list of channel names from file
    name = "", 
    )

# necessary to make uilist work
    bpy.types.Scene.MiN_ch_index = IntProperty(
        name = "", 
        )

    bpy.types.Scene.MiN_enable_ui = BoolProperty(
        name = "", 
        default = False,
    )

    bpy.types.WindowManager.MiN_load_running = BoolProperty(
        name="",
        default=False,
        options={'HIDDEN', 'SKIP_SAVE'},
    )

    bpy.types.WindowManager.MiN_cancel_load_requested = BoolProperty(
        name="",
        default=False,
        options={'HIDDEN', 'SKIP_SAVE'},
    )

    bpy.types.Scene.MiN_update_data = BoolProperty(
        name = "",
        description = "Replace data, resolution and storage on this holder, including RAM streams",
        default = True,
    )

    bpy.types.Scene.MiN_update_settings = BoolProperty(
        name = "",
        description = "Update microscopy nodes channel settings, reapplies import transforms, so will move your data.",
        default = True,
    )

    bpy.types.Scene.MiN_load_with_mask = BoolProperty(
        name = "",
        description = "Reload only volume voxels remaining after spatial masking, such as the slice cube. Useful for loading a selected region of datasets larger than RAM. Shader visibility is ignored; label masks and surfaces are not yet supported",
        default = False,
        update = update_load_with_mask,
    )

    bpy.types.Scene.MiN_ram_status = bpy.props.StringProperty(options={'SKIP_SAVE'})
    bpy.types.Scene.MiN_progress_str = bpy.props.StringProperty(
    name = "",
    description = "current process in load",
    default="",
)


def unregister_scene_props():
    for prop in (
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
