"""Transfer complete label surfaces to Blender without touching the grid buffer."""
from contextlib import contextmanager

import bpy
import numpy as np

from ..io.mesher import LabelMesh

_OWNED = "_MiN_label_helper"


def _build_mesh(result: LabelMesh):
    vertices, triangles, quads, ids = result
    mesh = bpy.data.meshes.new("Microscopy labels")
    try:
        mesh[_OWNED] = True
        if not len(vertices):
            return mesh
        mesh.vertices.add(len(vertices))
        mesh.attributes["position"].data.foreach_set("vector", np.ascontiguousarray(vertices, "f4").ravel())
        mesh.attributes.new("oid", "INT", "POINT").data.foreach_set("value", np.ascontiguousarray(ids, "i4"))
        corners = np.concatenate((triangles.ravel(), quads.ravel()), dtype="i4")
        if corners.size and (corners.min() < 0 or corners.max() >= len(vertices)):
            raise ValueError("Invalid vertex index in label mesh")
        starts = np.concatenate((3 * np.arange(len(triangles), dtype="i4"),
                                 triangles.size + 4 * np.arange(len(quads), dtype="i4")))
        mesh.loops.add(len(corners))
        mesh.polygons.add(len(starts))
        mesh.polygons.foreach_set("loop_start", starts)
        mesh.attributes[".corner_vert"].data.foreach_set("value", corners)
        mesh.update(calc_edges=True)
        if mesh.validate():
            raise ValueError("Invalid label mesh topology")
        return mesh
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise


def release_unused(objects=None):
    """Only remove our helpers when the original scene link is their sole user."""
    for obj in list(bpy.data.objects) if objects is None else objects:
        if not obj.get(_OWNED) or obj.library or obj.users > 1:
            continue
        if obj.users and not any(obj.name in scene.collection.objects for scene in obj.users_scene):
            continue
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh and mesh.get(_OWNED) and not mesh.users:
            bpy.data.meshes.remove(mesh)


@contextmanager
def stage_helpers(scene, channels):
    """Build and validate once per shared worker result before changing any binding."""
    helpers = {}
    try:
        for channel in channels:
            result = channel.values
            if channel.product != "label_mesh" or result is None or id(result) in helpers:
                continue
            mesh = _build_mesh(result)
            obj = bpy.data.objects.new(mesh.name, mesh)
            helpers[id(result)] = obj
            obj[_OWNED] = True
            obj.hide_render = True
            scene.collection.objects.link(obj)
            for layer in scene.view_layers:
                obj.hide_set(True, view_layer=layer)
        yield helpers
    finally:
        release_unused(helpers.values())


def bind_helpers(channels, helpers):
    """A new copy can join a resident delivery using its sibling's live socket."""
    replaced = set()
    for channel in channels:
        if channel.product != "label_mesh" or channel.key is None:
            continue
        if channel.values is None and not channel.inputs_dirty:
            continue
        helper = helpers.get(id(channel.values))
        if channel.key and helper is None:
            helper = next((n.inputs["Mesh Helper"].default_value for n in channel.nodes
                           if n.inputs["Mesh Helper"].default_value), None)
        for node in channel.nodes:
            socket = node.inputs["Mesh Helper"]
            if socket.default_value != helper:
                if socket.default_value:
                    replaced.add(socket.default_value)
                socket.default_value = helper
            node.inputs["Grid Origin"].default_value = channel.origin
            node.inputs["Voxel Size"].default_value = channel.step
        channel.inputs_dirty = False
        channel.values = None
    release_unused(replaced)


def clear_helper(node):
    socket = node.inputs.get("Mesh Helper")
    if socket and socket.default_value:
        previous = socket.default_value
        socket.default_value = None
        release_unused([previous])
