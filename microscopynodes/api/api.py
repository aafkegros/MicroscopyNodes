"""Synchronous file imports that leave the GUI form and selection alone."""
from ..blender_state.import_pipeline import build_request, run_import
from ..data_model import CacheOption, DatasetModel, FilePath, Resolution
from ..file_to_array.options import resolve_cache
from .dataset import Dataset


def load(model: DatasetModel) -> Dataset:
    """Load an editable configuration into the current scene on Blender's main thread."""
    request = build_request(model)
    resolve_cache(request.model)
    return Dataset(run_import(request))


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
