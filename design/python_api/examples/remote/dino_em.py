"""View the FIB-SEM volume in greyscale under a sun lamp."""
import bpy
from cmap import Colormap

# Blender's Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# For a local checkout use this import instead
# import microscopynodes as micn

URL = "https://s3.embl.de/microscopynodes/FIBSEM_dino.zarr"
ds = micn.Dataset(name="Dino EM")
with ds.volume() as volume:
    em = volume.import_grid(URL, channel=0, name="EM", resolution="dynamic")
    volume.add_channel(
        "EM", grid=em.o.grid,
        shader=micn.VolumeShader(
            colormap=Colormap(["black", "white"]), emission=False,
            contrast_limits=(0., 1.), alpha_mode="Constant Alpha",
            alpha_limits=(0., 1.), opacity=.05,
        ),
    )

light = bpy.data.lights.new("EM illumination", "SUN")
light.energy = 3
sun = bpy.data.objects.new(light.name, light)
sun.rotation_euler = (.6, .3, 0)
bpy.context.scene.collection.objects.link(sun)
