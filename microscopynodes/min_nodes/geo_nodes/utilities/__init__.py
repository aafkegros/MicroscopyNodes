import bpy

from ..ops import draw_groups
from .import_microscopy_meshes import ImportMicroscopyMeshes
from .import_microscopy_volume import ImportMicroscopyVolume
from .nodeActiveGridPositions import ActiveGridPositions
from .nodeExplodeInstances import ExplodeInstances


MENU_GROUPS = (
    ImportMicroscopyMeshes,
    ImportMicroscopyVolume,
    ActiveGridPositions,
    ExplodeInstances,
)


class MIN_MT_UTILITIES_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_UTILITIES_ADD"
    bl_label = "Utilities"

    def draw(self, context):
        draw_groups(self.layout, MENU_GROUPS)


CLASSES = [MIN_MT_UTILITIES_ADD]
