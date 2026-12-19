"""Two source nodes, two derived grids, one shared material."""
import microscopynodes as micn
from microscopynodes.nodes import geometry as mg
from sample import specimen

ds = micn.add_image(
    specimen(), channel_axis=0, channel_names=["Nucleus", "Signal"],
    scale=(0.4, 0.1, 0.1), visualize=False,
)
assert not ds.volume.exists
with ds.volume() as volume:
    nucleus = volume.import_grid(ds.sources["Nucleus"])
    signal = volume.import_grid(ds.sources["Signal"])
    split = mg.MaskGrid(
        grid=signal.o.grid, with_="Grid", mask=nucleus.o.grid, holder=ds.holder.object,
    )
    inside = volume.add_channel(
        "Inside", grid=split.o.inside_mask,
        shader=micn.VolumeShader(colormap="inferno", contrast_limits=(0, 1)),
    )
    outside = volume.add_channel(
        "Outside", grid=split.o.outside_mask, shader=inside.shader.copy(),
    )

assert ds.volume.exists
outside.shader.colormap = "viridis"
assert inside.shader.material == outside.shader.material == ds.volume.material
assert inside.shader.slot != outside.shader.slot

# Replace the link without changing the branch or its animation.
with ds.volume() as volume:
    clipped = mg.MaskGrid(
        grid=volume.bundle["Inside"].grid, with_="Box",
        object=ds.slicecube.object, holder=ds.holder.object,
    )
    volume.replace_channel("Inside", grid=clipped.o.inside_mask)
