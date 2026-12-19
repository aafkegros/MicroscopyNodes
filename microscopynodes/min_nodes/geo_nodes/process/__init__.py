import bpy

from ..ops import draw_groups
from .nodeCustomConvolution import CustomConvolution
from .nodeDifferenceOfBoxBlurs import DifferenceOfBoxBlurs
from .nodeEdgeBlobDetection import EdgeBlobDetection
from .nodeGradientMagnitude import GradientMagnitude
from .nodeSharpen import Sharpen


MENU_GROUPS = (
    DifferenceOfBoxBlurs,
    Sharpen,
    GradientMagnitude,
    EdgeBlobDetection,
    CustomConvolution,
)


class MIN_MT_PROCESS_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_PROCESS_ADD"
    bl_label = "Process"

    def draw(self, context):
        operator = self.layout.operator(
            "node.add_node",
            text="Box Blur",
        )
        operator.type = "GeometryNodeGridMean"
        operator.use_transform = True
        draw_groups(self.layout, MENU_GROUPS)


CLASSES = [MIN_MT_PROCESS_ADD]
