"""Opt-in EM settings for one file channel using the shared live shader controls."""
import bpy
import numpy as np
from cmap import Colormap

IMAGE_PATH = ""  # Leave blank for a synthetic membrane.

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


def open_em(path: str, density: float = 1.0) -> micn.Dataset:
    if not 0 <= density <= 1000:
        raise ValueError("Choose density in [0, 1000]")
    model = micn.DatasetModel.from_file(path)
    model.channels = model.channels[:1]
    channel = model.channels[0]
    channel.viz.volume = True
    channel.viz.surface = channel.viz.labelmask = False
    channel.viz.emission = False
    channel.viz.cmap = Colormap(["black", "white"])
    ds = micn.Dataset(model)
    output = next(iter(ds.volume.channels.values()))
    output.shader.apply(micn.VolumeShader(
        alpha_mode="Constant Alpha", alpha_limits=(0., 1.), opacity=density / 10,
        contrast_limits=(0., 1.), emission=False,
    ))
    return ds


if __name__ == "__main__":
    if not IMAGE_PATH:
        import tempfile
        from pathlib import Path
        import tifffile

        z, y, x = np.ogrid[-12:13, -32:33, -32:33]
        shell = np.exp(-((np.sqrt((2 * z)**2 + y**2 + x**2) - 20)**2) / 4)
        IMAGE_PATH = str(Path(tempfile.mkdtemp(dir=bpy.app.tempdir)) / "membrane.tif")
        tifffile.imwrite(IMAGE_PATH, shell.astype("float32"), metadata={"axes": "ZYX"},
                         photometric="minisblack")
    ds = open_em(IMAGE_PATH, density=.5)
    # A scattering volume needs illumination.
    light = bpy.data.lights.new("EM illumination", "SUN")
    light.energy = 3
    sun = bpy.data.objects.new(light.name, light)
    sun.rotation_euler = (.6, .3, 0)
    bpy.context.scene.collection.objects.link(sun)
