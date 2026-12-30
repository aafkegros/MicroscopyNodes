import bpy
from bpy.props import BoolProperty, EnumProperty
import tempfile
from types import SimpleNamespace

ADDON_PACKAGE = __package__.rsplit(".", 1)[0]


class MicroscopyNodesPreferences(bpy.types.AddonPreferences):
    from .channels import ChannelDescriptor
    bl_idname = ADDON_PACKAGE

    def set_channels(self, context):
        prefs = addon_preferences(bpy.context)
        while len(prefs.channels)-1 < prefs.n_default_channels:
            ch = len(prefs.channels)
            channel = prefs.channels.add()
            from ..models import ChannelVizModel
            from .channels import surf_resolution_value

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

    ram_limit_mib: bpy.props.IntProperty(
        name="Streaming Data Budget (MiB)", default=512, min=1, soft_max=8192,
        description="Shared size of uncompressed samples at their native dtype. The decoded cache uses up to 25% extra. Processing and Blender geometry use additional memory",
    )
    ram_slice_cube: BoolProperty(
        name="Cull by Slice Cube", default=False,
        description="Only read chunks intersecting each dataset's Slice Cube, in addition to view culling",
    )
    ram_view: EnumProperty(
        name="Culling",
        items=[
            ("AUTO", "Automatic", "Follow the largest 3D viewport, load the full extent within budget when none is visible, and use the active camera for final renders"),
            ("CAMERA", "Camera", "Follow the active scene camera"),
            ("NONE", "Off", "Disable camera and viewport culling"),
        ],
        default="AUTO",
    )

    channels : bpy.props.CollectionProperty(type=ChannelDescriptor)
    
    label_mesher: EnumProperty(
        name="Labelmasking",
        description="Mesher for file-backed label masks. Import or reload data to apply",
        items=[
            ("zmesh", "Marching Cubes", "Generate triangle meshes with zmesh on import or data reload"),
            ("openvdb", "Dual Contouring", "Mesh all labels in one OpenVDB pass on import or data reload"),
        ],
        default="zmesh",
    )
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
        row.label(text='Data storage "Temporary" default:')
        row.label(text=tempfile.gettempdir())
        col = layout.column(align=True)
        col.label(text="Default channel settings to set for new files.")
        col.prop(self, "n_default_channels")
        col.prop(self, "slice_cube_mode")
        col.template_list("SCENE_UL_Channels", "", self, "channels", bpy.context.scene, "MiN_ch_index", rows=6,sort_lock=True)
        col = layout.column()
        # col.label(text="Transformations upon import:")
        col.prop(self, "surf_resolution")
        row = col.row()
        row.label(text="Labelmasking:")
        row.prop(self, "label_mesher", text="")
        col.prop(self, "rescale_trigger_gib")
        col.prop(self, "ram_view", text="RAM Culling")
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
                label_mesher="zmesh",
                invert_color=False,
                always_show_xyz_pixel_sizes=False,
                n_default_channels=8,
                rescale_trigger_gib=1.0,
                slice_cube_mode="SHADER",
                ram_limit_mib=512, ram_view="AUTO", ram_slice_cube=False,
                channels=[default_channel(ix) for ix in range(8)],
            )
        return DEFAULT_PREFERENCES


def default_channel(ix=0):
    from ..models import ChannelVizModel
    viz = ChannelVizModel(ix=ix)
    return SimpleNamespace(
        ix=ix,
        name=viz.name,
        to_channelviz=lambda: ChannelVizModel(ix=ix),
    )


DEFAULT_PREFERENCES = None
    
CLASSES = [MicroscopyNodesPreferences]
