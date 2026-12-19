import bpy

from ..ops import draw_groups
from .nodeMeshRegionprops import MeshRegionprops
from .nodeProjectGridToMesh import ProjectGridToMesh
from .nodeSampleGridOnMesh import SampleGridOnMesh


MENU_GROUPS = (
    SampleGridOnMesh,
    ProjectGridToMesh,
    MeshRegionprops,
)


class MIN_MT_MEASURE_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_MEASURE_ADD"
    bl_label = "Measure / Project"

    def draw(self, context):
        draw_groups(self.layout, MENU_GROUPS)
        operator = self.layout.operator(
            "node.add_node",
            text="Attribute Statistic",
        )
        operator.type = "GeometryNodeAttributeStatistic"
        operator.use_transform = True


CLASSES = [MIN_MT_MEASURE_ADD]
