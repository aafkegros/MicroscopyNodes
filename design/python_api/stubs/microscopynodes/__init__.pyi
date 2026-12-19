"""Design-only public interface. Use the stubs directory as a type-checker root."""
from collections.abc import Sequence
from . import geometry as geometry
from .models import (
    ChannelDataModel as ChannelDataModel, ChannelModel as ChannelModel,
    ChannelVizModel as ChannelVizModel, DatasetModel as DatasetModel,
    Contrast as Contrast, PerChannel as PerChannel, Cache, Image, Palette, Path, Resolution,
)
from .scene import (
    Scene as Scene, Dataset as Dataset, Volume as Volume, VolumeChannel as VolumeChannel,
    MeshRepresentation as MeshRepresentation, MeshChannel as MeshChannel,
)
from .shader import (
    VolumeShader as VolumeShader, VolumeBranch as VolumeBranch,
    MeshShader as MeshShader, MeshBranch as MeshBranch,
)

def load(model: DatasetModel, *, visualize: bool = True) -> Dataset:
    """Prepare sources and holder, optionally building the default representations."""
    ...

def open(
    path: Path, *, resolution: Resolution | None = None,
    cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
    axes_order: str | None = None, visualize: bool = True,
) -> Dataset:
    """Load DatasetModel.from_file(path, ...)."""
    ...

def add_image(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette] | None = None,
    contrast_limits: Contrast | PerChannel[Contrast] | None = None,
    opacity: float | Sequence[float] | None = None, visualize: bool = True,
) -> Dataset:
    """Load DatasetModel.from_image(data, ...)."""
    ...

def add_labels(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette] | None = None, visualize: bool = True,
) -> Dataset:
    """Load DatasetModel.from_labels(data, ...)."""
    ...
