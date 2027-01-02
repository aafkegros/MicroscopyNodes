"""Run in an empty scene. Use camera view (Numpad 0) and scrub frames 0–10."""
import bpy
import numpy as np
from mathutils import Vector

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn
from nodebpy import TreeBuilder, geometry as g, shader as s


# A cell moves across an 11-frame acquisition, sampled every 30 seconds.
t, z, y, x = np.ogrid[:11, -6:6, -32:32, -48:48]
data = np.exp(-(((x - 5 * (t - 5)) / 14)**2 + (y / 15)**2 + (z / 4)**2))
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 0, 10
scene.frame_set(0)
ds = micn.Dataset(
    data.astype("float32"), name="Migration", axes_order="tzyx",
    pixel_size=(0.125, 0.125, 0.5), unit="µm",
    volume=False, surface=True, iso_threshold=0.4, emission=True,
)
holder = ds.holder.object
if ds.axes is not None:
    ds.axes.object.hide_render = True
    ds.axes.object.hide_set(True)
bpy.context.view_layer.update()

# An orthographic camera keeps the physical scale constant across depth.
scene.render.resolution_x = scene.render.resolution_y = 1024
camera = bpy.data.objects.new("Acquisition", bpy.data.cameras.new("Acquisition"))
scene.collection.objects.link(camera)
scene.camera = camera
center = holder.matrix_world @ Vector(ds.holder.dataset_extents / 2)
span = 1.15 * max(ds.holder.dataset_size)
camera.location = center + Vector((0, 0, 2 * span))
camera.data.type = "ORTHO"
camera.data.ortho_scale = span
camera.data.clip_start = 0.01 * span
camera.data.clip_end = 4 * span

# White, self-lit text remains readable without adding scene lights.
ink = bpy.data.materials.new("Annotation ink")
ink.use_nodes = True
with TreeBuilder.shader(ink.node_tree, arrange="simple", clear=True):
    s.MaterialOutput(surface=s.Emission(color=(1, 1, 1, 1)))


def annotation(name, x, y, build):
    """Place a mesh in camera-local XY, in front of the specimen."""
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    scene.collection.objects.link(obj)
    obj.parent = camera
    obj.location = (x * span, y * span, -span)
    with TreeBuilder.geometry(name, arrange="simple") as tree:
        mesh = g.RealizeInstances(geometry=build().o.mesh)
        g.SetMaterial(geometry=mesh, material=ink).o.geometry >> tree.outputs.geometry("Geometry")
    obj.modifiers.new(name, "NODES").node_group = tree.tree
    return obj


mg = micn.nodes.geometry
# Use the holder's displayed timepoint. Playback FPS does not set acquisition time.
clock = annotation("Elapsed time", -0.44, 0.38, lambda: mg.TimeAnnotation(
    holder=holder, frame_period=30, input_unit="s", output_unit="min",
    decimals=1, size=span * 0.06,
))
# Rigid keeps a known physical length. ScaleBarDynamic instead derives the
# printed length from the annotation object's X scale when you resize it.
bar = annotation("Scale bar", -0.44, -0.44, lambda: mg.ScaleBarRigid(
    holder=holder, length=2, unit="µm", size=span * 0.06,
))
bpy.context.view_layer.update()
