import bpy

from ..ops import draw_groups
from .nodeAlignTextToActiveCamera import AlignTextToActiveCamera
from .nodeScale import ScaleGrid
from .nodeScaleBarDynamic import ScaleBarDynamic
from .nodeScaleBarRigid import ScaleBarRigid
from .nodeTimeAnnotation import TimeAnnotation


MENU_GROUPS = (
    ScaleGrid,
    ScaleBarDynamic,
    ScaleBarRigid,
    TimeAnnotation,
    AlignTextToActiveCamera,
)


class MIN_MT_ANNOTATION_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_ANNOTATION_ADD"
    bl_label = "Annotation"

    def draw(self, context):
        draw_groups(self.layout, MENU_GROUPS)


CLASSES = [MIN_MT_ANNOTATION_ADD]
