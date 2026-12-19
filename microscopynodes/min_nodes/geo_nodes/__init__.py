import bpy

from .nodeCrosshatch import Crosshatch
from .nodeHolderBundleInputs import HolderBundleInputs
from .annotation.nodeGridVerts import GridVerts
from .annotation.nodeScaleBox import ScaleBox
from .utilities.nodeMicroscopyGridToPoints import MicroscopyGridToPoints
from . import annotation
from . import combine_channels
from . import masking
from . import measure
from . import ops
from . import process
from . import utilities


class MIN_MT_GEOMETRY_NODES_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_GEOMETRY_NODES_ADD"
    bl_label = "Microscopy Nodes"

    def draw(self, context):
        layout = self.layout
        layout.menu(
            "MIN_MT_COMBINE_CHANNELS_ADD",
            text="Combine Channels",
            icon="MOD_ARRAY",
        )
        layout.menu(
            "MIN_MT_MASKING_ADD",
            text="Masking",
            icon="MOD_MASK",
        )
        layout.menu(
            "MIN_MT_ANNOTATION_ADD",
            text="Annotation",
            icon="FONT_DATA",
        )
        layout.menu(
            "MIN_MT_CMAP_ADD",
            text="LUTs",
            icon="COLOR",
        )
        layout.menu(
            "MIN_MT_MEASURE_ADD",
            text="Measure / Project",
            icon="GIZMO",
        )
        layout.menu(
            "MIN_MT_PROCESS_ADD",
            text="Process",
            icon="SMOOTHCURVE",
        )
        layout.menu(
            "MIN_MT_UTILITIES_ADD",
            text="Utilities",
            icon="TOOL_SETTINGS",
        )


def MIN_add_geometry_node_menu(self, context):
    area = getattr(context, "area", None)
    space = getattr(context, "space_data", None)
    area_ui_type = getattr(area, "ui_type", None)
    tree_type = getattr(space, "tree_type", None)

    if area_ui_type == "GeometryNodeTree" or tree_type == "GeometryNodeTree":
        self.layout.menu(
            "MIN_MT_GEOMETRY_NODES_ADD",
            text="Microscopy Nodes",
            icon="VOLUME_DATA",
        )


# Retain programmatic lookup for helpers that do not appear in the Add menu.
NODE_GROUPS = {
    group._name: group
    for group in (
        Crosshatch, HolderBundleInputs, GridVerts, ScaleBox, MicroscopyGridToPoints,
        *annotation.MENU_GROUPS,
        *combine_channels.MENU_GROUPS,
        *masking.MENU_GROUPS,
        *measure.MENU_GROUPS,
        *process.MENU_GROUPS,
        *utilities.MENU_GROUPS,
    )
}

CLASSES = [
    MIN_MT_GEOMETRY_NODES_ADD,
] + annotation.CLASSES + combine_channels.CLASSES + masking.CLASSES + measure.CLASSES + process.CLASSES + utilities.CLASSES + ops.CLASSES


def geometry_node_group(name):
    group = NODE_GROUPS.get(name)
    return group.create_group() if group is not None else None
