"""Two source nodes, two derived grids, one shared material."""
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


model = micn.DatasetModel.from_image(
    specimen(), channel_axis=0, channel_names=["Nucleus", "Signal"],
    scale=(0.4, 0.1, 0.1),
)
ds = micn.Dataset()
assert not ds.volume.exists
with ds.volume() as volume:
    nucleus = volume.import_grid(model.sources["Nucleus"])
    signal = volume.import_grid(model.sources["Signal"])
    assert ds.holder is not None
    split = mg.MaskGrid(
        grid=signal.o.grid, with_="Grid", mask=nucleus.o.grid, holder=ds.holder.object,
    )
    inside = volume.add_channel(
        "Inside", grid=split.o.inside_mask,
        shader=micn.VolumeShader(colormap="inferno", contrast_limits=(0, 1)),
    )
    outside = volume.add_channel(
        "Outside", grid=split.o.outside_mask, shader=micn.VolumeShader(colormap="viridis", contrast_limits=(0, 1)),
    )

assert ds.volume.exists
assert inside.shader_slot != outside.shader_slot

# Replace the link without changing the branch or its animation.
with ds.volume() as volume:
    clipped = mg.MaskGrid(
        grid=volume.channels["Inside"].grid, with_="Box",
        object=ds.slicecube.object, holder=ds.holder.object,
    )
    volume.replace_channel("Inside", grid=clipped.o.inside_mask)
