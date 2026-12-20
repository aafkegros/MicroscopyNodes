"""Start with a blank graph. Both input arrays have a source-local index of zero."""
import numpy as np

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

mg = micn.nodes.geometry


def specimen() -> np.ndarray:
    z, y, x = np.ogrid[-8:9, -32:33, -32:33]
    radius_sq = (4 * z) ** 2 + y**2 + x**2
    nucleus = radius_sq <= 20**2
    signal = np.exp(-((4 * z) ** 2 + y**2 + (x - 18) ** 2) / 180)
    return np.stack([nucleus, signal]).astype("float32")


mask_data, signal_data = specimen()
ds = micn.Dataset("Overlay")

# Explicit registration is useful when several representations will use a source.
mask = ds.add_source(micn.Source(
    mask_data, name="Nucleus", axes_order="zyx", pixel_size=(0.1, 0.1, 0.4),
))

with ds.volume() as volume:
    nucleus = volume.import_grid(mask)
    # A standalone source can also be registered on first use.
    signal = volume.import_grid(micn.Source(
        signal_data, name="Signal", axes_order="zyx", pixel_size=(0.1, 0.1, 0.4),
    ))
    assert ds.holder is not None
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

assert ds.sources["Signal"].data.ix == ds.sources["Nucleus"].data.ix == 0
assert ds.sources["Signal"].identifier != ds.sources["Nucleus"].identifier


def overlay_file(path: str) -> None:
    """Add a spatially registered file later. Its metadata must align with the data."""
    with ds.volume() as volume:
        imported = volume.import_grid(micn.Source(path, name="Reference"))
        volume.add_channel("Reference", grid=imported.o.grid, source=ds.sources["Reference"])
