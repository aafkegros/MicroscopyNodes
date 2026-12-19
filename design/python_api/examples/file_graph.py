"""Build two derived volume outputs on a file-backed or streaming dataset."""
import microscopynodes as micn
from microscopynodes import geometry as mg


def masked_signal(image_path: str, mask_path: str) -> micn.Dataset:
    with micn.Dataset("Overlay").volume() as volume:
        ds = volume.dataset
        signal = volume.import_grid(micn.ChannelModel.from_file(image_path, name="Signal"))
        mask = volume.import_grid(micn.ChannelModel.from_file(mask_path, name="Mask"))
        split = mg.MaskGrid(
            grid=signal.o.grid, with_="Grid", mask=mask.o.grid, holder=ds.holder.object,
        )
        volume.add_channel("Inside", grid=split.o.inside_mask, shader=micn.VolumeShader(colormap="inferno"))
        volume.add_channel("Outside", grid=split.o.outside_mask)
    ds.volume.bundle["Outside"].visible = False
    return ds
