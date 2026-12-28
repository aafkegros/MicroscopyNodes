"""Show a microscopy grid and its isosurface in the same Blender object."""
import numpy as np
from nodebpy import geometry as g

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

z, y, x = np.ogrid[-16:17, -24:25, -24:25]
data = np.exp(-((x / 14)**2 + (y / 10)**2 + (z / 8)**2)).astype("float32")
ds = micn.Dataset(name="Microscopy")
with ds.multichannel("Cells") as cells:
    raw = cells.import_grid(data, name="DNA")
    dna = cells.add_channel("Signal", grid=raw.o.grid,
                            shader=micn.VolumeShader(colormap="magma", opacity=.3))
    mesher = g.GridToMesh(grid=dna.grid, threshold=.45)
    outline = cells.add_channel("Outline", mesh=mesher.o.mesh,
                                shader=micn.MeshShader(colormap="cyan"))
    outline.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.)
