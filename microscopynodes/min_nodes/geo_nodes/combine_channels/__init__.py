import bpy

from ..ops import draw_groups
from .nodeIterateOverGrids import IterateOverGrids
from .nodeIterateOverMeshes import IterateOverMeshes
from .nodeIterateOverSubvolumes import IterateOverSubvolumes
from .nodeJoinMicroscopyGridsAndMeshes import JoinMicroscopyGridsAndMeshes
from .nodeMaxOfGrids import MaxOfGrids
from .nodeMergeSubvolumesToGrid import MergeSubvolumesToGrid
from .nodeSumOfGrids import SumOfGrids


MENU_GROUPS = (
    SumOfGrids,
    MaxOfGrids,
    MergeSubvolumesToGrid,
    IterateOverGrids,
    IterateOverMeshes,
    IterateOverSubvolumes,
    JoinMicroscopyGridsAndMeshes,
)


class MIN_MT_COMBINE_CHANNELS_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_COMBINE_CHANNELS_ADD"
    bl_label = "Combine Channels"

    def draw(self, context):
        draw_groups(self.layout, MENU_GROUPS)


CLASSES = [MIN_MT_COMBINE_CHANNELS_ADD]
