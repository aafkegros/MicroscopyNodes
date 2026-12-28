"""Public models, Blender wrappers and array helpers exported at the package root.

Use `DatasetModel` and `SourceModel` for configuration, `Dataset` for live
Blender access and `add_image` or `add_labels` for array-axis calibration.
"""
from collections.abc import Sequence

from cmap import Colormap

from .models.types import ColormapLike, FileCacheOption, FilePath, Image
from .models import (
    ChannelModel, ChannelVizModel, Contrast, DatasetModel, MeshShader, SceneModel, SourceModel, VolumeShader,
)
from .dataset import Dataset
from .scene import Scene
from .objects.multichannel import MultiChannelObject
from .objects.inputs import ChannelInput
from .objects.channels import MeshChannel, VolumeChannel
from .materials.branches import MeshBranch, VolumeBranch

__all__ = [
    "add_image", "add_labels",
    "ChannelModel", "ChannelVizModel", "Contrast", "DatasetModel",
    "SceneModel", "SourceModel", "Dataset", "Scene", "MultiChannelObject",
    "ChannelInput", "MeshChannel", "VolumeChannel", "MeshBranch", "VolumeBranch",
    "MeshShader", "VolumeShader",
]


def __dir__() -> list[str]:
    return sorted(__all__)


def add_image(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    emission: bool | Sequence[bool | None] | None = None,
    colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
    contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
    opacity: float | Sequence[float | None] | None = None,
) -> Dataset:
    """Create a volume dataset from a NumPy or Dask array in the current scene.

    Infers YX, ZYX or TCZYX. For a 4D array, specify `channel_axis` for a multichannel volume or
    `axes_order` to identify time explicitly. Supply `scale` and `translate` in spatial array
    order, omitting time and channel axes.

    Set `emission=False` for scattering instead of emission. A single emission flag,
    colormap name, `Colormap`, opacity or contrast tuple applies to every channel.
    Lists require one entry per channel. `None` preserves the channel default.
    For an editable configuration use `DatasetModel.from_image`.
    """
    return Dataset(DatasetModel.from_image(
        data, name=name, channel_axis=channel_axis, axes_order=axes_order,
        channel_names=channel_names, scale=scale, translate=translate, unit=unit,
        emission=emission, colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
    ))


def add_labels(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    emission: bool | Sequence[bool | None] | None = None,
    colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
    cache_option: FileCacheOption = "TEMPORARY", cache_path: FilePath | None = None,
) -> Dataset:
    """Create a new dataset with one label mesh channel per input channel.

    Accepts integer or boolean NumPy and Dask arrays. Axis inference, `scale` and `translate`
    follow `add_image`. The resulting mesh channels are available on
    `dataset.labelmask.channels`. Set `emission` for all meshes or supply one flag per
    channel, using `None` to preserve individual defaults.

    Label meshes require file storage. The default cache is temporary. Set `cache_option="PATH"`
    and `cache_path` to keep the generated files for later sessions.
    """
    return Dataset(DatasetModel.from_labels(
        data, name=name, channel_axis=channel_axis, axes_order=axes_order,
        channel_names=channel_names, scale=scale, translate=translate, unit=unit,
        emission=emission, colormap=colormap, cache_option=cache_option, cache_path=cache_path,
    ))
