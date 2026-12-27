"""Edit two branches of one shader tree at different levels of control."""
import numpy as np
from nodebpy import shader as s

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


contrast: list[micn.Contrast] = [
    (0.05, 0.95),
    [(0.0, 0.0), (0.25, 0.6), (1.0, 1.0)],
]
ds = micn.add_image(
    specimen(), channel_axis=0, channel_names=["Nucleus", "Signal"],
    colormap=[["black", "cyan"], "inferno"],  # One colormap per channel.
    contrast_limits=contrast,
)
assert ds.volume.exists
nucleus = ds.volume.channels["Nucleus"].shader
signal = ds.volume.channels["Signal"].shader
assert isinstance(nucleus, micn.VolumeBranch) and isinstance(signal, micn.VolumeBranch)

# On a single shader, the list describes one gradient.
signal.colormap = [(0., "black"), (.3, "darkred"), (1., "gold")]
signal.alpha_limits = (0.05, 0.9)
signal.opacity = 0.8
print(signal.color_lut.color_ramp.elements[0].position)

# Insert a curve before the existing contrast ramp. Preserve alpha processing.
with signal.edit() as branch:
    branch.contrast_input = branch.intensity ** 2

# Replace only the nucleus contribution to Add Shaders.
with nucleus.edit() as branch:
    absorption = s.VolumeAbsorption(color=branch.color, density=branch.alpha)
    branch.output = absorption.o.volume
