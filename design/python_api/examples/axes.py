"""Run in an empty scene. Inspect the grid in Material Preview from above."""
from math import radians

import bpy
import numpy as np

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


# A stack of 0.5 µm sections with 0.125 µm pixels in the image plane.
z, y, x = np.ogrid[-6:6, -32:32, -48:48]
cell = np.exp(-((x / 29)**2 + (y / 19)**2 + (z / 4)**2))
ds = micn.Dataset(
    cell.astype("float32"), name="Calibrated cell", axes_order="zyx",
    pixel_size=(0.125, 0.125, 0.5), unit="µm",  # Native pixel sizes are XYZ.
    volume=False, surface=True, iso_threshold=0.4,
)
axes = ds.axes
if axes is None:
    raise RuntimeError("This dataset has no axes object")

# Blender identifies modifier inputs by socket identifier. Look them up by label.
modifier = axes.gn_mod


def set_input(label, value):
    socket = modifier.node_group.interface.items_tree[label]
    getattr(modifier.properties.inputs, socket.identifier).value = value


# Leave three walls open. Use one micrometre between grid lines on all three axes.
set_input("Tick Step (µm)", 1.0)
set_input("Grid", True)
set_input("Line thickness", 0.45)
set_input("frontface culling", False)
for face in ("xy top", "yz top", "zx top"):
    set_input(face, False)
axes.object.update_tag()  # Re-evaluate the edited modifier inputs.

# The axes material may be shared. Give only this Scale Grid a teal copy.
material_socket = axes.node_group.nodes["Scale Grid"].inputs["Material"]
material = material_socket.default_value.copy()
material.name = "Teal grid"
material_socket.default_value = material
color = next(node for node in material.node_tree.nodes if node.type == "RGB")
color.outputs[0].default_value = (0.04, 0.7, 0.6, 1.0)

# Moving the holder moves both the specimen and its calibrated axes.
ds.holder.object.rotation_euler.z = radians(20)
bpy.context.view_layer.update()
