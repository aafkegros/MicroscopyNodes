"""Synchronous file imports that leave the GUI form and selection alone."""
from ..blender_state.import_pipeline import build_request, run_import
from ..data_model import CacheOption, DatasetModel, FilePath, Resolution
from ..file_to_array.options import resolve_cache
from ..blender_state import Dataset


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
