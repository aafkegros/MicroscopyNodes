"""Two volumes and a derived mesh with independent materials in one dataset."""
import numpy as np
from nodebpy import geometry as g

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

z, y, x = np.ogrid[-16:17, -24:25, -24:25]
radius = np.sqrt(x**2 + y**2 + z**2)
dna = np.exp(-(radius / 10)**2).astype("float32")
membrane = np.exp(-((radius - 14) / 1.5)**2).astype("float32")

ds = micn.Dataset(name="Cell")
with ds.volume("Fluorescence") as fluorescence:
    nucleus = fluorescence.import_grid(dna, name="DNA")
    signal = fluorescence.add_channel("Signal", grid=nucleus.o.grid)

with ds.volume("Membrane") as shell:
    raw = shell.import_grid(membrane, name="Membrane signal")
    shell.add_channel("Signal", grid=raw.o.grid,
                      shader=micn.VolumeShader(colormap="magma", opacity=.15))

with ds.mesh("Annotations") as annotations:
    grid = annotations.read_grid(signal)
    mesher = g.GridToMesh(grid=grid, threshold=.45)
    outline = annotations.add_channel("Nucleus", mesh=mesher.o.mesh)
    outline.expose_input("Threshold", mesher.i.threshold, min_value=0., max_value=1.)

# Rebind the existing membrane import. Its shader and downstream links survive.
membrane_input = shell.sources["Membrane signal"]
sharper = micn.SourceModel.from_array(membrane**2, name="Membrane signal")
membrane_input.update_source(sharper)
placement = membrane_input.affine
placement[0, 3] += 1.0
membrane_input.update_affine(placement)

# Modifier keys stay local to this dataset even when Blender suffixes object names.
objects = ds.objects
signal_shader = objects["Membrane"].channels["Signal"].shader
assert isinstance(signal_shader, micn.VolumeBranch)
signal_shader.opacity = .25
print(list(objects))
