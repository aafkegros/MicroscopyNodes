"""Use ordinary bpy objects for a camera and a quarter turn around the holder."""
from math import pi

import bpy
import microscopynodes as micn
from sample import specimen

ds = micn.add_image(specimen()[1])
assert ds.volume.exists
holder = ds.holder.object
scene = bpy.context.scene
bpy.context.view_layer.update()
camera = bpy.data.objects.new("Overview", bpy.data.cameras.new("Overview"))
scene.collection.objects.link(camera)
scene.camera = camera
span = max(*ds.volume.object.dimensions, 1.0)
camera.location = holder.matrix_world.translation
camera.location.z += 3 * span
camera.data.clip_end = 10 * span
camera.data.type = "ORTHO"
camera.data.ortho_scale = 3 * span

holder.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
holder.rotation_euler.z += pi / 2
holder.keyframe_insert(data_path="rotation_euler", index=2, frame=60)
scene.frame_set(1)
