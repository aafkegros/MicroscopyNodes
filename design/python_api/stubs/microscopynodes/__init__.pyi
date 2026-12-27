"""Design-only public interface. Use the stubs directory as a type-checker root."""
from collections.abc import Sequence
from cmap import Colormap, ColormapLike
from bpy.types import Node
from . import nodes as nodes
from .nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes
from .models import (
    ChannelModel as ChannelModel, SourceModel as SourceModel,
    ChannelVizModel as ChannelVizModel, DatasetModel as DatasetModel,
    SceneModel as SceneModel, Contrast as Contrast, Affine, Cache, Image, Path,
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

def update_source(node: _ImportNode, source: SourceModel) -> ImportMicroscopyVolume | ImportMicroscopyMeshes: ...
def update_affine(node: _ImportNode, affine: Affine) -> None: ...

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
    cache_option: Cache = "TEMPORARY", cache_path: Path | None = None,
) -> Dataset:
    """Load DatasetModel.from_labels(data, ...)."""
    ...
