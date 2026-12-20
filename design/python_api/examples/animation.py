"""Use ordinary bpy objects for a camera and a quarter turn around the holder."""
import bpy
import numpy as np
from math import pi
from mathutils import Vector

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


def specimen() -> np.ndarray:
    z, y, x = np.ogrid[-8:9, -32:33, -32:33]
    radius_sq = (4 * z) ** 2 + y**2 + x**2
    nucleus = radius_sq <= 20**2
    signal = np.exp(-((4 * z) ** 2 + y**2 + (x - 18) ** 2) / 180)
    return np.stack([nucleus, signal]).astype("float32")


ds = micn.add_image(specimen()[1])
assert ds.volume.exists
assert ds.holder is not None
holder = ds.holder.object
scene = bpy.context.scene
bpy.context.view_layer.update()
camera = bpy.data.objects.new("Overview", bpy.data.cameras.new("Overview"))
scene.collection.objects.link(camera)
scene.camera = camera
span = max(ds.holder.dataset_size)
camera.location = holder.matrix_world @ Vector(ds.holder.dataset_extents / 2)
camera.location.z += 3 * span
camera.data.clip_end = 10 * span
camera.data.type = "ORTHO"
camera.data.ortho_scale = 1.6 * span

holder.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
holder.rotation_euler.z += pi / 2
holder.keyframe_insert(data_path="rotation_euler", index=2, frame=60)
scene.frame_set(1)
