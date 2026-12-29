"""Test-only public interface. Use the stubs directory as a type-checker root."""
from collections.abc import Sequence
from cmap import Colormap, ColormapLike
import microscopynodes.nodes as _nodes
from . import recipes as recipes
from .models import (
    ChannelModel as ChannelModel, SourceModel as SourceModel,
    ChannelVizModel as ChannelVizModel, DatasetModel as DatasetModel,
    SceneModel as SceneModel, Contrast as Contrast, FileCacheOption, Image, Path,
)
from .scene import (
    ChannelInput as ChannelInput, Scene as Scene, Dataset as Dataset, MultiChannelObject as MultiChannelObject,
    VolumeChannel as VolumeChannel,
    MeshChannel as MeshChannel,
)
from .shader import (
    VolumeShader as VolumeShader, VolumeBranch as VolumeBranch,
    MeshShader as MeshShader, MeshBranch as MeshBranch,
)

nodes = _nodes

def register() -> None: ...
def unregister() -> None: ...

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
    """Load DatasetModel.from_image(data, ...)."""
    ...

def add_labels(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    emission: bool | Sequence[bool | None] | None = None,
    colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
    cache_option: FileCacheOption = "TEMPORARY", cache_path: Path | None = None,
) -> Dataset:
    """Load DatasetModel.from_labels(data, ...)."""
    ...
