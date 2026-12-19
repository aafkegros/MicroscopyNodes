"""Two equivalent models. Only the chosen one creates Blender objects."""
import microscopynodes as micn
import numpy as np
from sample import specimen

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
    channel.viz.cmap = palette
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
    assert left.data.axes_order == right.data.axes_order == "zyx"
    assert left.data.unit == right.data.unit == 1e-6
    np.testing.assert_allclose(left.data.affine_matrix, right.data.affine_matrix)
    assert left.viz.opacity == right.viz.opacity
    assert left.viz.contrast_limits == right.viz.contrast_limits
    assert left.viz.cmap == right.viz.cmap

ds = micn.load(adapted)
assert ds.volume.exists
print(ds.channels["Signal"].data.data.shape, ds.volume.bundle.keys())
