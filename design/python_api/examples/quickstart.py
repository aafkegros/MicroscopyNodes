"""Proposed syntax. Each call creates an independent dataset."""
import microscopynodes as min
from sample import specimen

image = specimen()
ds = min.add_image(image[1])
labels = min.add_labels(image[0].astype("uint16"))

# Build a volume directly and keep the dataset for later edits.
with min.Dataset().volume() as volume:
    overlay = volume.dataset
    signal = volume.import_grid(min.ChannelModel.from_array(
        image[1], name="Signal", axes_order="zyx",
    ))
    volume.add_channel("Signal", grid=signal.o.grid, source=overlay.channels["Signal"])

overlay.volume.bundle["Signal"].shader.colormap = "inferno"


# Choose one of these equivalent file workflows for your own data.
def convenient(path: str) -> min.Dataset:
    return min.open(path)


def native(path: str) -> min.Dataset:
    model = min.DatasetModel.from_file(path)
    print(model.channels[0].data.source_axes_order)
    return min.load(model)
