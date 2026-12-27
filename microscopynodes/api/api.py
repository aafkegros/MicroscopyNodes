"""Synchronous dataset imports."""
from collections.abc import Sequence

from ..data_model import (
    CacheOption, Contrast, DatasetModel, FilePath, Image, Palette, PerChannel,
)
from ..blender_state import Dataset


def add_image(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette | None] | None = None,
    contrast_limits: Contrast | PerChannel[Contrast | None] | None = None,
    opacity: float | Sequence[float | None] | None = None,
) -> Dataset:
    """Create a volume dataset from a NumPy or Dask array in the current scene.

    Infers YX, ZYX or TCZYX. For a 4D array, specify `channel_axis` for a multichannel volume or
    `axes_order` to identify time explicitly. Supply `scale` and `translate` in spatial array
    order, omitting time and channel axes.

    A single colormap, opacity or contrast curve applies to every channel. Supply one colormap
    or opacity per channel as a sequence. Wrap separate contrast ranges or curves in
    `PerChannel`. For an editable configuration use `DatasetModel.from_image`.
    """
    return Dataset(DatasetModel.from_image(
        data, name=name, channel_axis=channel_axis, axes_order=axes_order,
        channel_names=channel_names, scale=scale, translate=translate, unit=unit,
        colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
    ))


def add_labels(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette | None] | None = None,
    cache_option: CacheOption = "TEMPORARY", cache_path: FilePath | None = None,
) -> Dataset:
    """Create a new dataset with one label mesh channel per input channel.

    Accepts integer or boolean NumPy and Dask arrays. Axis inference, `scale` and `translate`
    follow `add_image`. The resulting mesh channels are available on
    `dataset.labelmask.channels`.

    Label meshes require file storage. The default cache is temporary. Set `cache_option="PATH"`
    and `cache_path` to keep the generated files for later sessions.
    """
    return Dataset(DatasetModel.from_labels(
        data, name=name, channel_axis=channel_axis, axes_order=axes_order,
        channel_names=channel_names, scale=scale, translate=translate, unit=unit,
        colormap=colormap, cache_option=cache_option, cache_path=cache_path,
    ))
