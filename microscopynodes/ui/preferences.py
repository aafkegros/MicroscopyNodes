import bpy
from bpy.props import StringProperty, BoolProperty, EnumProperty
from pathlib import Path
import tempfile
from types import SimpleNamespace

ADDON_PACKAGE = __package__.rsplit(".", 1)[0]


class MicroscopyNodesPreferences(bpy.types.AddonPreferences):
    from .channel_list import ChannelDescriptor
    bl_idname = ADDON_PACKAGE

    def set_channels(self, context):
        prefs = addon_preferences(bpy.context)
        while len(prefs.channels)-1 < prefs.n_default_channels:
            ch = len(prefs.channels)
            channel = prefs.channels.add()
            from ..data_model import ChannelVizModel
            from .channel_list import surf_resolution_value

            viz = ChannelVizModel(
                ix=ch,
                surf_resolution=surf_resolution_value(prefs.surf_resolution),
            )
            channel.from_channelviz(viz)
        while len(prefs.channels)-1 >= prefs.n_default_channels:
            prefs.channels.remove(len(prefs.channels)-1)

    n_default_channels : bpy.props.IntProperty(
        name = 'Defined default channels',
        min= 1,
        max=20,
        default =8,
        update=set_channels
    )
    extra_channel_slots : bpy.props.IntProperty(
        name='Extra channel slots',
        description='Additional channel slots to reserve beyond the current dataset channel count',
        min=0,
        max=20,
        default=2,
    )
    rescale_trigger_gib: bpy.props.FloatProperty(
        name="Automatic downsampling threshold (GiB)",
        description="Add downsampled resolution options when the dataset exceeds this size",
        min=0.0,
        default=1.0,
    )
    slice_cube_mode: EnumProperty(
        name="On load slice cube mode",
        items=[
            (
                "GEOMETRY",
                "Geometry",
                "Slice cube masks data in Geometry Nodes. This is more flexible and allows for easy reloading of visible data. May cause jagged edges in dense renders.",
                "GEOMETRY_NODES",
                0,
            ),
            (
                "SHADER",
                "Shader",
                "Clip rendered materials with the Slice Cube shader node. More accurate box slicing, but strictly only on bounding boxes.",
                "MATERIAL",
                1,
            ),
        ],
        default="SHADER",
    )

    
    cache_path: StringProperty(
        description = 'Only used if cache option is PATH',
        options = {'TEXTEDIT_UPDATE'},
        default = str(Path('~', '.microscopynodes').expanduser()),
        subtype = 'DIR_PATH',
    )
    def change_storage(self, context):
        from ..file_to_array.arrayoptions import default_scale

        scene = context.scene
        if scene and getattr(scene, "MiN_array_options", None):
            scene.MiN_selected_array_option = default_scale(scene, self)

    cache_option: bpy.props.EnumProperty(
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

    ram_pixel_ratio: bpy.props.FloatProperty(
        name="Pixels per Voxel", default=1.0, min=0.1, soft_max=8.0,
        description="Target projected size of a voxel. Smaller values request finer levels",
    )
    ram_limit_mib: bpy.props.IntProperty(
        name="RAM Limit (MiB)", default=512, min=1, soft_max=8192,
        description="Per-dataset streaming budget across channels, excluding Blender and GPU allocations",
    )
    ram_view: EnumProperty(
        name="Culling",
        items=[
            ("VIEWPORT", "Viewport", "Follow the largest 3D viewport in this window"),
            ("CAMERA", "Camera", "Follow the active scene camera"),
            ("NONE", "Off", "Fit the full volume into the streaming budget"),
        ],
        default="VIEWPORT",
    )

    channels : bpy.props.CollectionProperty(type=ChannelDescriptor)
    
    surf_resolution : bpy.props.EnumProperty(
        name = "Meshing density of surfaces and masks",
        items=[
            ("0", "Actual","Takes the actual grid size, most accurate, but heavy on RAM." ,"EVENT_A", 0),
            ("1", "Fine", "Close to actual grid meshing, but more flexible" ,"EVENT_F", 1),
            ("2", "Medium", "Medium density mesh","EVENT_M", 2),
            ("3", "Coarse","Coarse mesh minimizes the RAM usage of surface encoding.", "EVENT_C", 3),
        ], 
        description= "Coarser will be less RAM intensive",
        default='0',
    )
    invert_color : bpy.props.BoolProperty(
        name="Invert Color",
        description = "Invert color lookup tables on load",
        default = False
    )
    always_show_xyz_pixel_sizes: BoolProperty(
        name="Always Show Separate XYZ Pixel Sizes",
        description="Show separate X, Y, and Z pixel size fields even when X and Y match",
        default=False,
    )

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.prop(self, 'cache_path', text='Data storage "Path" default:')
        row = layout.row()
        row.label(text='Data storage "Temporary" default:')
        row.label(text=tempfile.gettempdir())
        col = layout.column(align=True)
        col.label(text="Default channel settings to set for new files.")
        col.prop(self, "n_default_channels")
        col.prop(self, "extra_channel_slots")
        col.prop(self, "slice_cube_mode")
        col.template_list("SCENE_UL_Channels", "", self, "channels", bpy.context.scene, "MiN_ch_index", rows=6,sort_lock=True)
        col = layout.column()
        # col.label(text="Transformations upon import:")
        col.prop(self, "surf_resolution")
        col.prop(self, "rescale_trigger_gib")
        col.prop(self, "invert_color")
        col.prop(self, "always_show_xyz_pixel_sizes")
        row = layout.row()
        row.prop(bpy.context.scene, 'MiN_remake', 
                        text = 'Overwrite files (debug, does not persist between sessions)', icon_value=0, emboss=True)


def addon_preferences(context: bpy.types.Context | None = None):
    global DEFAULT_PREFERENCES
    try:
        context = context or bpy.context
        return context.preferences.addons[ADDON_PACKAGE].preferences
    except (AttributeError, KeyError, RuntimeError, TypeError):
        if DEFAULT_PREFERENCES is None:
            DEFAULT_PREFERENCES = SimpleNamespace(
                surf_resolution="0",
                invert_color=False,
                always_show_xyz_pixel_sizes=False,
                n_default_channels=8,
                extra_channel_slots=2,
                rescale_trigger_gib=1.0,
                slice_cube_mode="SHADER",
                cache_option="IN_RAM",
                ram_pixel_ratio=1.0, ram_limit_mib=512, ram_view="VIEWPORT",
                cache_path=str(Path("~", "microscopynodes_cache").expanduser()),
                channels=[default_channel(ix) for ix in range(8)],
            )
        return DEFAULT_PREFERENCES


def default_channel(ix=0):
    from ..data_model import ChannelVizModel
    viz = ChannelVizModel(ix=ix)
    return SimpleNamespace(
        ix=ix,
        name=viz.name,
        to_channelviz=lambda: ChannelVizModel(ix=ix),
    )


DEFAULT_PREFERENCES = None
    
CLASSES = [MicroscopyNodesPreferences]
