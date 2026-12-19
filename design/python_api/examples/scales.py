"""Choose one workflow. Scene placement, sampling and storage are independent choices."""
from pathlib import Path

import microscopynodes as min
from sample import specimen


def calibrated_scene() -> min.Dataset:
    scene = min.Scene.current()
    scene.import_scale = "MICROMETER_SCALE"  # 1 µm maps to 1 Blender meter for all holders.
    model = min.DatasetModel.from_array(
        specimen(), axes_order="czyx", pixel_size=(0.1, 0.1, 0.4), unit="µm",
        channel_names=["Nucleus", "Signal"],
    )
    assert scene.output_scale == 1e-6
    return min.load(model)


def streaming(path: str) -> min.Dataset:
    return min.open(path, cache_option="IN_RAM", resolution="dynamic")


def fixed_level(path: str) -> min.Dataset:
    return min.open(path, cache_option="IN_RAM", resolution=0)


def exported(path: str, directory: Path) -> min.Dataset:
    return min.open(path, cache_option="PATH", cache_path=directory, resolution=0)
