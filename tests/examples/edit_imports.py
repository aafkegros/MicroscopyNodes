"""Edit a shared import on an existing holder and append an independent surface."""
import tempfile
from pathlib import Path

import bpy
import numpy as np
import tifffile

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

# Generate two small files that the reader can reopen after a storage change.
folder = Path(tempfile.mkdtemp(dir=bpy.app.tempdir))
original, replacement = folder / "original.tif", folder / "replacement.tif"
z, y, x = np.ogrid[-8:9, -8:9, -8:9]
for path, center in [(original, -2), (replacement, 2)]:
    image = np.exp(-((x - center)**2 + y**2 + z**2) / 16)
    tifffile.imwrite(path, image.astype("float32"), metadata={"axes": "ZYX"}, photometric="minisblack")

with micn.Dataset(name="Cells").multichannel("Signal") as obj:
    raw = obj.import_grid(original, name="Image", cache_option="IN_RAM", resolution=0)
    obj.add_channel("Dim", grid=raw.o.grid, shader=micn.VolumeShader(opacity=.2))
    obj.add_channel("Bright", grid=raw.o.grid, shader=micn.VolumeShader(opacity=.8))

# Start here with the holder object of an existing graph with the same names.
holder = obj.dataset.holder.object
ds = micn.Dataset.from_holder(holder)
signal = ds.objects["Signal"].sources["Image"]
assert isinstance(signal, micn.nodes.geometry.ImportMicroscopyVolume)
signal.update_source(replacement)  # Both channels follow the same import.

# Changing Location in the node editor leaves a file export pending.
signal.node.cache_option = "TEMPORARY"
pending, current = signal.requested_settings, signal.applied_settings
print(pending, current)
signal.apply_settings()  # Synchronous for this small file.
cached = signal.applied_settings
print(cached)

# Switch back to dynamic RAM streaming directly from Python.
signal.update_storage(cache_option="IN_RAM", resolution=None)

# A recipe creates its own import even when it reads the same file.
with ds.multichannel("Signal") as cells:
    outline = micn.recipes.surface(cells, replacement, name="Outline", iso_threshold=.4)
