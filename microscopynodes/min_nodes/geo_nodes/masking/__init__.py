import bpy

from ..ops import draw_groups
from .nodeMaskGrid import MaskGrid
from .nodeMaskMesh import MaskMesh
from .nodeSplitToSubvolumes import SplitToSubvolumes


MENU_GROUPS = (
    MaskGrid,
    MaskMesh,
    SplitToSubvolumes,
)


class MIN_MT_MASKING_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_MASKING_ADD"
    bl_label = "Masking"

    def draw(self, context):
        draw_groups(self.layout, MENU_GROUPS)


CLASSES = [MIN_MT_MASKING_ADD]
