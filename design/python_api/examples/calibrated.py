"""Two equivalent models. Only the chosen one creates Blender objects."""
import numpy as np
from cmap import Colormap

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


data = specimen()
names = ["Nucleus", "Signal"]
native = micn.DatasetModel.from_array(
    data, name="Cell", axes_order="czyx", channel_names=names, unit="µm",
    affine=[
        [0.1, 0, 0, 3],
        [0, 0.1, 0, 2],
        [0, 0, 0.4, 1],
        [0, 0, 0, 1],
    ],
)
for channel, palette in zip(native.channels, ["cyan", "magenta"]):
    channel.viz.cmap = Colormap(palette)
    channel.viz.contrast_limits = (0.05, 0.95)
    channel.viz.opacity = 0.7

adapted = micn.DatasetModel.from_image(
    data, name="Cell", channel_axis=0, channel_names=names, unit="µm",
    scale=(0.4, 0.1, 0.1), translate=(1, 2, 3),
    colormap=["cyan", "magenta"], contrast_limits=(0.05, 0.95), opacity=0.7,
)
assert len(native.channels) == len(adapted.channels) == 2
for left, right in zip(native.channels, adapted.channels):
    assert left.name == right.name
    assert left.source.axes_order == right.source.axes_order == "zyx"
    assert left.source.unit == right.source.unit == 1e-6
    np.testing.assert_allclose(left.source.affine_matrix, right.source.affine_matrix)
    assert left.viz.opacity == right.viz.opacity
    assert left.viz.contrast_limits == right.viz.contrast_limits
    assert left.viz.cmap == right.viz.cmap

ds = micn.Dataset(adapted)
assert ds.volume.exists
print(adapted.channels[1].source.data.shape, ds.volume.channels.keys())
