"""Start with a blank graph. Both input arrays have a source-local index of zero."""
import microscopynodes as micn
from microscopynodes import geometry as mg
from sample import specimen

mask_data, signal_data = specimen()
ds = micn.Dataset("Overlay")

# Explicit registration is useful when several representations will use a source.
mask = ds.add_source(micn.ChannelModel.from_array(
    mask_data, name="Nucleus", axes_order="zyx", pixel_size=(0.1, 0.1, 0.4),
))

with ds.volume() as volume:
    nucleus = volume.import_grid(mask)
    # A standalone source can also be registered on first use.
    signal = volume.import_grid(micn.ChannelModel.from_array(
        signal_data, name="Signal", axes_order="zyx", pixel_size=(0.1, 0.1, 0.4),
    ))
    split = mg.MaskGrid(
        grid=signal.o.grid, with_="Grid", mask=nucleus.o.grid, holder=ds.holder.object,
    )
    volume.add_channel(
        "Nuclear signal", grid=split.o.inside_mask,
        shader=micn.VolumeShader(
            colormap="inferno",
            contrast_limits=[(0.0, 0.0), (0.25, 0.6), (0.8, 0.9), (1.0, 1.0)],
        ),
    )

assert ds.channels["Signal"].data.ix == ds.channels["Nucleus"].data.ix == 0
assert ds.channels["Signal"].identifier != ds.channels["Nucleus"].identifier


def overlay_file(path: str) -> None:
    """Add a spatially registered file later. Its metadata must align with the data."""
    reference = micn.ChannelModel.from_file(path, channel=0, name="Reference")
    with ds.volume() as volume:
        imported = volume.import_grid(reference)
        volume.add_channel("Reference", grid=imported.o.grid, source=ds.channels["Reference"])
