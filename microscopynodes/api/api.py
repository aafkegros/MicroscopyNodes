"""Source construction and synchronous imports."""
from collections.abc import Sequence
from os import PathLike
from typing import overload

from ..blender_state.import_pipeline import build_request, run_import
from ..data_model import (
    Affine, CacheOption, Contrast, DatasetModel, FilePath, Image, Palette,
    PerChannel, PixelSize, Resolution, SourceModel,
)
from ..blender_state import Dataset


@overload
def Source(data: FilePath, *, channel: int = 0, name: str | None = None,
           axes_order: str | None = None, resolution: int | None = None) -> SourceModel: ...


@overload
def Source(data: Image, *, channel: int = 0, name: str | None = None,
           axes_order: str | None = None, pixel_size: PixelSize | None = None,
           affine: Affine | None = None, unit: str | float = "µm") -> SourceModel: ...


def Source(
    data: FilePath | Image, *, channel: int = 0, name: str | None = None,
    axes_order: str | None = None, resolution: int | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    unit: str | float | None = None,
) -> SourceModel:
    """Select one zero-based channel from a file or array without creating Blender objects."""
    if isinstance(data, (str, PathLike)):
        if pixel_size is not None or affine is not None or unit is not None:
            raise TypeError("File sources use the reader's calibration")
        return SourceModel.from_file(data, channel=channel, name=name,
                                     axes_order=axes_order, resolution=resolution)
    if resolution is not None:
        raise TypeError("resolution is only available for file sources")
    return SourceModel.from_array(data, channel=channel, name=name, axes_order=axes_order,
                                  pixel_size=pixel_size, affine=affine, unit="µm" if unit is None else unit)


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
