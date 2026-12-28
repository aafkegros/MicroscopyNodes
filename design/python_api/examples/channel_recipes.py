"""Combine fluorescence, an isosurface and segmented objects in one graph."""
import numpy as np

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

z, y, x = np.ogrid[-12:13, -16:17, -24:25]
left = np.exp(-((x + 10)**2 + y**2 + z**2) / 60)
right = np.exp(-((x - 10)**2 + y**2 + z**2) / 45)
signal = (left + right).astype("float32")
labels = np.where(left > .6, 1, np.where(right > .6, 2, 0)).astype("uint16")

ds = micn.Dataset(name="Microscopy")
with ds.multichannel("Cells") as cells:
    fluorescence = micn.recipes.volume(cells, signal, name="Signal", colormap="magma")
    outline = micn.recipes.surface(cells, signal, name="Outline", iso_threshold=.2)
    nuclei = micn.recipes.labelmask(cells, labels, name="Nuclei")

fluorescence.shader.opacity = .35
outline.inputs["Include"].value = False
