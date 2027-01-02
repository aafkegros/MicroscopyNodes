"""Run in an empty scene. Scrub frames 1–81 in Solid view to scan along X."""
import bpy
import numpy as np
from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


# Three overlapping cells at different depths along the scan.
z, y, x = np.ogrid[-12:12, -32:32, -48:48]
cells = sum(np.exp(-(((x - cx) / 22)**2 + ((y - cy) / 14)**2 + (z / 8)**2))
            for cx, cy in [(-30, -10), (0, 10), (30, -6)])
model = micn.DatasetModel.from_array(
    cells.astype("float32"), name="Optical sections", axes_order="zyx",
    pixel_size=(0.125, 0.125, 0.25), unit="µm",
    volume=False, surface=True, iso_threshold=0.35,
)
# Clip the grid before meshing. The separate RAM slice-culling preference
# controls which data blocks are read. This script leaves it unchanged.
model.slice_cube_mode = "GEOMETRY"
ds = micn.Dataset(model)
slicer = ds.slicecube
if slicer is None:
    raise RuntimeError("This dataset has no slice cube")
cube = slicer.object

# The cube is parented to the holder. Its local scale is half its width.
width = ds.holder.dataset_extents[0]
thickness = 2.0  # µm in the holder's local coordinates
cube.scale.x = thickness / 2
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 81
for frame, center in [(1, thickness / 2), (81, width - thickness / 2)]:
    cube.location.x = center
    cube.keyframe_insert(data_path="location", index=0, frame=frame)

# Keep the existing animation on other objects and change only this curve.
curves = animdata_get_channelbag_for_assigned_slot(cube.animation_data).fcurves
for point in curves.find("location", index=0).keyframe_points:
    point.interpolation = "LINEAR"
scene.frame_set(1)
