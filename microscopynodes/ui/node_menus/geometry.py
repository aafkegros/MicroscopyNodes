"""Blender Geometry Nodes Add menu categories and ordering."""
import bpy

from ...nodes import geometry as mg
from .geometry_ops import draw_groups


class MIN_MT_ANNOTATION_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_ANNOTATION_ADD"
    bl_label = "Annotation"

    groups = (
        mg.ScaleGrid,
        mg.ScaleBarDynamic,
        mg.ScaleBarRigid,
        mg.TimeAnnotation,
        mg.AlignTextToActiveCamera,
    )

    def draw(self, context):
        draw_groups(self.layout, self.groups)


class MIN_MT_COMBINE_CHANNELS_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_COMBINE_CHANNELS_ADD"
    bl_label = "Combine Channels"

    groups = (
        mg.SumOfGrids,
        mg.MaxOfGrids,
        mg.MergeSubvolumesToGrid,
        mg.IterateOverGrids,
        mg.IterateOverMeshes,
        mg.IterateOverSubvolumes,
        mg.JoinMicroscopyGridsAndMeshes,
    )

    def draw(self, context):
        draw_groups(self.layout, self.groups)


class MIN_MT_MASKING_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_MASKING_ADD"
    bl_label = "Masking"

    groups = (
        mg.MaskGrid,
        mg.MaskMesh,
        mg.SplitToSubvolumes,
    )

    def draw(self, context):
        draw_groups(self.layout, self.groups)


class MIN_MT_MEASURE_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_MEASURE_ADD"
    bl_label = "Measure / Project"

    groups = (
        mg.SampleGridOnMesh,
        mg.ProjectGridToMesh,
        mg.MeshRegionprops,
    )

    def draw(self, context):
        draw_groups(self.layout, self.groups)
        operator = self.layout.operator(
            "node.add_node",
            text="Attribute Statistic",
        )
        operator.type = "GeometryNodeAttributeStatistic"
        operator.use_transform = True


class MIN_MT_PROCESS_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_PROCESS_ADD"
    bl_label = "Process"

    groups = (
        mg.DifferenceOfBoxBlurs,
        mg.Sharpen,
        mg.GradientMagnitude,
        mg.EdgeBlobDetection,
        mg.CustomConvolution,
    )

    def draw(self, context):
        operator = self.layout.operator(
            "node.add_node",
            text="Box Blur",
        )
        operator.type = "GeometryNodeGridMean"
        operator.use_transform = True
        draw_groups(self.layout, self.groups)


class MIN_MT_UTILITIES_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_UTILITIES_ADD"
    bl_label = "Utilities"

    groups = (
        mg.ImportMicroscopyMeshes,
        mg.ImportMicroscopyVolume,
        mg.ActiveGridPositions,
        mg.ExplodeInstances,
    )

    def draw(self, context):
        draw_groups(self.layout, self.groups)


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


CATEGORIES = (
    MIN_MT_ANNOTATION_ADD,
    MIN_MT_COMBINE_CHANNELS_ADD,
    MIN_MT_MASKING_ADD,
    MIN_MT_MEASURE_ADD,
    MIN_MT_PROCESS_ADD,
    MIN_MT_UTILITIES_ADD,
)

CLASSES = [MIN_MT_GEOMETRY_NODES_ADD, *CATEGORIES]
