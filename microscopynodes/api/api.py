"""Source construction and synchronous imports."""
from os import PathLike
from typing import overload

from ..blender_state.import_pipeline import build_request, run_import
from ..data_model import Affine, CacheOption, DatasetModel, FilePath, Image, PixelSize, Resolution, SourceModel
from ..file_to_array.options import resolve_cache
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


def load(model: DatasetModel, *, visualize: bool = True) -> Dataset:
    """Load an editable configuration into the current scene on Blender's main thread."""
    request = build_request(model)
    resolve_cache(request.model)
    if not visualize:
        dataset = Dataset(request.model.name, cache_option=request.model.cache_option,
                          cache_path=request.model.cache_path, dynamic_scale=request.model.dynamic_scale)
        dataset._place_sources(request.model)
        return dataset
    return run_import(request)


def open(
    path: FilePath, *, resolution: Resolution | None = None,
    cache_option: CacheOption = "IN_RAM", cache_path: FilePath | None = None,
    axes_order: str | None = None, visualize: bool = True,
) -> Dataset:
    """Load a file with the same reader and visualization defaults as the panel."""
    return load(DatasetModel.from_file(
        path, resolution=resolution, cache_option=cache_option,
        cache_path=cache_path, axes_order=axes_order,
    ), visualize=visualize)
