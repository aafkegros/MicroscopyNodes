"""Choose one workflow. Scene placement, sampling and storage are independent choices."""
import numpy as np
from pathlib import Path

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



def calibrated_scene() -> micn.Dataset:
    scene = micn.Scene.current()
    scene.import_scale = "MICROMETER_SCALE"  # 1 µm maps to 1 Blender meter for all holders.
    model = micn.DatasetModel.from_array(
        specimen(), axes_order="czyx", pixel_size=(0.1, 0.1, 0.4), unit="µm",
        channel_names=["Nucleus", "Signal"],
    )
    assert scene.output_scale == 1e-6
    return micn.load(model)


def streaming(path: str) -> micn.Dataset:
    return micn.open(path, cache_option="IN_RAM", resolution="dynamic")


def fixed_level(path: str) -> micn.Dataset:
    return micn.open(path, cache_option="IN_RAM", resolution=0)


def exported(path: str, directory: Path) -> micn.Dataset:
    return micn.open(path, cache_option="PATH", cache_path=directory, resolution=0)


if __name__ == "__main__":
    ds = calibrated_scene()
    print("Meters per Blender unit", ds.scene.output_scale)
