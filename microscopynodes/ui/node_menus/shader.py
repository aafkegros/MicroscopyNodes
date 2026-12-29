"""Blender Shader Editor menus and color ramp actions."""
import bpy

from . import cmap_menus, lut_ops
from .channel_ops import MIN_OT_Add_Channel_Shader, MIN_OT_Add_Empty_Channel, channel_target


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


class MIN_MT_CHANNEL_SHADER_ADD(bpy.types.Menu):
    bl_label = "Add Channel Shader"

    def draw(self, context):
        from ...objects.channels import branch_for_input

        target = channel_target(context)
        if target is None:
            return
        bundle, tree = target
        for socket in bundle.inputs:
            if socket.type not in {"VALUE", "GEOMETRY"}:
                continue
            row = self.layout.row()
            row.enabled = branch_for_input(tree, socket) is None
            icon = "VOLUME_DATA" if socket.type == "VALUE" else "MESH_DATA"
            op = row.operator("microscopynodes.add_channel_shader", text=socket.name, icon=icon, translate=False)
            op.socket_id = socket.identifier
            op.object_uid = context.object.session_uid


class MIN_MT_SHADER_NODES_ADD(bpy.types.Menu):
    bl_idname = "MIN_MT_SHADER_NODES_ADD"
    bl_label = "Microscopy Nodes"

    def draw(self, context):
        target = channel_target(context)
        if target and any(s.type in {"VALUE", "GEOMETRY"} for s in target[0].inputs):
            self.layout.menu("MIN_MT_CHANNEL_SHADER_ADD", icon="MATERIAL")
        for kind, label in (("GRID", "Volume"), ("MESH", "Mesh")):
            self.layout.operator(
                "microscopynodes.add_empty_channel", text=f"Add Empty {label} Channel", icon="ADD",
            ).kind = kind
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
    MIN_MT_CHANNEL_SHADER_ADD,
    MIN_MT_SHADER_NODES_ADD,
    MIN_OT_Add_Channel_Shader,
    MIN_OT_Add_Empty_Channel,
    *cmap_menus.CLASSES,
    *lut_ops.CLASSES,
]
