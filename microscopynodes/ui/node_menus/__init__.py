"""Blender registration for the microscopy node menus."""
import bpy

from . import geometry, geometry_ops, shader, volume

CLASSES = shader.CLASSES + geometry.CLASSES + geometry_ops.CLASSES + volume.CLASSES


def register():
    if volume.clear_edits not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(volume.clear_edits)
    bpy.types.NODE_MT_add.append(shader.MIN_add_shader_node_menu)
    bpy.types.NODE_MT_add.append(geometry.MIN_add_geometry_node_menu)
    bpy.types.NODE_MT_context_menu.append(volume.context_menu)
    bpy.types.NODE_MT_context_menu.append(shader.MIN_context_shader_node_menu)


def unregister():
    volume.clear_edits()
    if volume.clear_edits in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(volume.clear_edits)
    bpy.types.NODE_MT_context_menu.remove(volume.context_menu)
    bpy.types.NODE_MT_context_menu.remove(shader.MIN_context_shader_node_menu)
    bpy.types.NODE_MT_add.remove(geometry.MIN_add_geometry_node_menu)
    bpy.types.NODE_MT_add.remove(shader.MIN_add_shader_node_menu)
