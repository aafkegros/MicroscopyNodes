"""A small CZYX scene with a nucleus and a signal crossing its boundary."""
import numpy as np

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


if __name__ == "__main__":
    ds = micn.add_image(specimen(), channel_axis=0, channel_names=["Nucleus", "Signal"])
