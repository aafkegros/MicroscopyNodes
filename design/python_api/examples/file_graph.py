"""Stream the signal in RAM and cache its mask on disk."""
import bpy
import numpy as np

IMAGE_PATH = ""  # Leave both paths blank for generated TIFFs.
MASK_PATH = ""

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


def masked_signal(image_path: str, mask_path: str) -> micn.Dataset:
    with micn.Dataset(name="Overlay").volume() as volume:
        ds = volume.dataset
        signal = volume.import_grid(image_path, name="Signal", cache_option="IN_RAM")
        mask = volume.import_grid(mask_path, name="Mask", cache_option="TEMPORARY", resolution=0)
        assert ds.holder is not None
        split = mg.MaskGrid(
            grid=signal.o.grid, with_="Grid", mask=mask.o.grid, holder=ds.holder.object,
        )
        volume.add_channel("Inside", grid=split.o.inside_mask, shader=micn.VolumeShader(colormap="inferno"))
        volume.add_channel("Outside", grid=split.o.outside_mask)
    volume.channels["Outside"].visible = False
    return ds


if __name__ == "__main__":
    # Supply both paths above to use your own spatially aligned files.
    if not IMAGE_PATH and not MASK_PATH:
        import tempfile
        from pathlib import Path
        import tifffile

        folder = Path(tempfile.mkdtemp(dir=bpy.app.tempdir))
        mask, image = specimen()
        IMAGE_PATH, MASK_PATH = str(folder / "image.tif"), str(folder / "mask.tif")
        for path, plane in [(IMAGE_PATH, image), (MASK_PATH, mask)]:
            tifffile.imwrite(path, plane, metadata={"axes": "ZYX"}, photometric="minisblack")
    ds = masked_signal(IMAGE_PATH, MASK_PATH)
