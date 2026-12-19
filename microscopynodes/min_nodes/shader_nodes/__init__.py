import bpy

from . import cmap_menus
from .nodeFilterGeometryByAttribute import FilterGeometryByAttribute
from .nodeMicroscopyShading import MicroscopyShading
from .nodeNormalizeLuminance import NormalizeLuminance
from .nodeSliceCube import SliceCube
from .handle_cmap import set_color_ramp_from_ch, get_colormap, colormap_to_lut
from . import channel_handling
from . import ops


class MIN_MT_CMAP_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_CMAP_ADD"
    bl_label = "Add LUT"

    def draw(self, context):
        cmap_menus.draw_category_menus(self, context, "microscopynodes.add_lut", "ADD")

class MIN_MT_CMAP_REPLACE(bpy.types.Menu):
    bl_idname = "MIN_MT_CMAP_REPLACE"
    bl_label = "Replace LUT"

    def draw(self, context):
        cmap_menus.draw_category_menus(self, context, "microscopynodes.replace_lut", "REPLACE")


class MIN_MT_SHADER_NODES_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_SHADER_NODES_ADD"
    bl_label = "Microscopy Nodes"

    def draw(self, context):
        self.layout.operator(
            "microscopynodes.add_empty_channel",
            text="Add Empty Channel",
            icon="ADD",
        )
        self.layout.menu("MIN_MT_CMAP_ADD", text="LUTs", icon="COLOR")


def MIN_add_shader_node_menu(self, context):
    if  context.area.ui_type == 'ShaderNodeTree':
        self.layout.menu(
            "MIN_MT_SHADER_NODES_ADD",
            text="Microscopy Nodes",
            icon="VOLUME_DATA",
        )


def MIN_context_shader_node_menu(self, context):
    if context.area.ui_type == 'ShaderNodeTree' and bpy.context.area.type == "NODE_EDITOR":
        if len(bpy.context.selected_nodes) == 1 and bpy.context.selected_nodes[0].type == 'VALTORGB':
            layout = self.layout
            layout.menu("MIN_MT_CMAP_REPLACE", text="Replace LUT", icon="COLOR")
            layout.operator("microscopynodes.reverse_lut", text="Reverse LUT", icon="ARROW_LEFTRIGHT")


CLASSES = [
    MIN_MT_CMAP_ADD,
    MIN_MT_CMAP_REPLACE,
    MIN_MT_SHADER_NODES_ADD,
] + channel_handling.CLASSES + cmap_menus.CLASSES + ops.CLASSES

NODE_GROUPS = {
    group._name: group
    for group in (NormalizeLuminance, MicroscopyShading, FilterGeometryByAttribute, SliceCube)
}


def shader_node_group(name):
    group = NODE_GROUPS.get(name)
    return group.create_group() if group is not None else None
