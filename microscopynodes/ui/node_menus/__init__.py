"""Blender registration for the microscopy node menus."""
import bpy

from . import geometry, geometry_ops, shader

CLASSES = shader.CLASSES + geometry.CLASSES + geometry_ops.CLASSES


def register():
    bpy.types.NODE_MT_add.append(shader.MIN_add_shader_node_menu)
    bpy.types.NODE_MT_add.append(geometry.MIN_add_geometry_node_menu)
    bpy.types.NODE_MT_context_menu.append(shader.MIN_context_shader_node_menu)


def unregister():
    bpy.types.NODE_MT_context_menu.remove(shader.MIN_context_shader_node_menu)
    bpy.types.NODE_MT_add.remove(geometry.MIN_add_geometry_node_menu)
    bpy.types.NODE_MT_add.remove(shader.MIN_add_shader_node_menu)
