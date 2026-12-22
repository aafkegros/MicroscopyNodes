"""Color the EM signal inside and outside the nucleus separately."""
# Blender's Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# For a local checkout use this import instead
# import microscopynodes as micn

URL = "https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr"
model = micn.DatasetModel.from_file(URL, resolution="dynamic")
ds = micn.Dataset("Dino nucleus", dynamic_scale=model.dynamic_scale)
with ds.volume() as volume:
    em = volume.import_grid(model.sources["Data"])
    nucleus = volume.import_grid(model.sources["Nucleus"])
    assert ds.holder is not None
    split = micn.nodes.geometry.MaskGrid(
        grid=em.o.grid, with_="Grid", mask=nucleus.o.grid, holder=ds.holder.object,
    )
    volume.add_channel(
        "Nuclear EM", grid=split.o.inside_mask,
        shader=micn.VolumeShader(colormap="inferno"),
    )
    volume.add_channel(
        "Surroundings", grid=split.o.outside_mask,
        shader=micn.VolumeShader(colormap="viridis", opacity=.1),
    )
