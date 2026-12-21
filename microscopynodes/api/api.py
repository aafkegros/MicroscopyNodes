"""Synchronous dataset imports."""
from collections.abc import Sequence

from ..blender_state.import_pipeline import build_request, run_import
from ..data_model import (
    CacheOption, Contrast, DatasetModel, FilePath, Image, Palette,
    PerChannel, Resolution,
)
from ..blender_state import Dataset


def load(model: DatasetModel) -> Dataset:
    """Build the configured channels. For custom graphs start with Dataset()."""
    request = build_request(model)
    loaded = run_import(request)
    assert loaded is not None  # A new import always requests data and settings.
    return loaded


def open(
    path: FilePath, *, resolution: Resolution | None = None,
    cache_option: CacheOption = "IN_RAM", cache_path: FilePath | None = None,
    axes_order: str | None = None,
) -> Dataset:
    """Load a file with the same reader and visualization defaults as the panel."""
    return load(DatasetModel.from_file(
        path, resolution=resolution, cache_option=cache_option,
        cache_path=cache_path, axes_order=axes_order,
    ))


def add_image(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette] | None = None,
    contrast_limits: Contrast | PerChannel[Contrast] | None = None,
    opacity: float | Sequence[float] | None = None,
) -> Dataset:
    """Load an image with spatial calibration in array order and optional channel settings."""
    return load(DatasetModel.from_image(
        data, name=name, channel_axis=channel_axis, axes_order=axes_order,
        channel_names=channel_names, scale=scale, translate=translate, unit=unit,
        colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
    ))


def add_labels(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette] | None = None,
    cache_option: CacheOption = "TEMPORARY", cache_path: FilePath | None = None,
) -> Dataset:
    """Load integer labels as meshes, using a temporary export unless a cache is specified."""
    return load(DatasetModel.from_labels(
        data, name=name, channel_axis=channel_axis, axes_order=axes_order,
        channel_names=channel_names, scale=scale, translate=translate, unit=unit,
        colormap=colormap, cache_option=cache_option, cache_path=cache_path,
    ))
