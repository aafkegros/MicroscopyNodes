"""Each call creates an independent dataset."""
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


image = specimen()
ds = micn.add_image(image[1])
labels = micn.add_labels(image[0].astype("uint16"))

# Build a volume directly and keep the dataset for later edits.
with micn.Dataset().volume() as volume:
    overlay = volume.dataset
    source = micn.Source(image[1], name="Signal")
    signal = volume.import_grid(source)
    volume.add_channel(
        "Signal", grid=signal.o.grid,
        shader=micn.VolumeShader(colormap="inferno"),
    )


# Separate the three independent examples in world space.
assert ds.holder and labels.holder and overlay.holder
spacing = 1.2 * max(ds.holder.dataset_size)
labels.holder.object.location.x -= spacing
overlay.holder.object.location.x += spacing


# Choose one of these equivalent file workflows for your own data.
def convenient(path: str) -> micn.Dataset:
    return micn.open(path)


def native(path: str) -> micn.Dataset:
    model = micn.DatasetModel.from_file(path)
    for name, source in model.sources.items():
        print(name, source.source_axes_order)
    return micn.load(model)
