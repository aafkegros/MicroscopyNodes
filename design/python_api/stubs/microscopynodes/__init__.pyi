"""Design-only public interface. Use the stubs directory as a type-checker root."""
from collections.abc import Sequence
from typing import overload
from bpy.types import Node
from . import nodes as nodes
from .nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes
from .models import (
    ChannelModel as ChannelModel, SourceModel as SourceModel,
    ChannelVizModel as ChannelVizModel, DatasetModel as DatasetModel,
    SceneModel as SceneModel, Contrast as Contrast, PerChannel as PerChannel, Affine, Cache, Image, Palette, Path, PixelSize, Resolution,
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

_ImportNode = Node | ImportMicroscopyVolume | ImportMicroscopyMeshes

def update_source(node: _ImportNode, source: SourceModel | ImportMicroscopyVolume | ImportMicroscopyMeshes) -> ImportMicroscopyVolume | ImportMicroscopyMeshes: ...
def update_affine(node: _ImportNode, affine: Affine) -> None: ...

@overload
def Source(data: Path, *, channel: int = 0, name: str | None = None,
           axes_order: str | None = None, resolution: int | None = None) -> SourceModel: ...


@overload
def Source(data: Image, *, channel: int = 0, name: str | None = None,
           axes_order: str | None = None, pixel_size: PixelSize | None = None,
           affine: Affine | None = None, unit: str | float = "µm") -> SourceModel: ...


def load(model: DatasetModel) -> Dataset:
    """Build the channels configured on the model."""
    ...

def open(
    path: Path, *, resolution: Resolution | None = None,
    cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
    axes_order: str | None = None,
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
    opacity: float | Sequence[float] | None = None,
) -> Dataset:
    """Load DatasetModel.from_image(data, ...)."""
    ...

def add_labels(
    data: Image, *, name: str | None = None,
    channel_axis: int | None = None, axes_order: str | None = None,
    channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
    translate: Sequence[float] | None = None, unit: str | float = "µm",
    colormap: Palette | Sequence[Palette] | None = None,
    cache_option: Cache = "TEMPORARY", cache_path: Path | None = None,
) -> Dataset:
    """Load DatasetModel.from_labels(data, ...)."""
    ...
