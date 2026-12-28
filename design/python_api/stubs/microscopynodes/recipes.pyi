from collections.abc import Sequence
from cmap import Colormap, ColormapLike
from .models import Affine, Cache as CacheOption, FileCacheOption, Path as FilePath, Image, PixelSize, Resolution, SourceModel
from .scene import MeshChannel, VolumeChannel, MultiChannelObject
from .shader import VolumeShader, MeshShader



def volume(
    obj: MultiChannelObject, source: SourceModel | FilePath | Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None, colormap: ColormapLike | Colormap | None = None,
    shader: VolumeShader | None = None,
) -> VolumeChannel: ...


def surface(
    obj: MultiChannelObject, source: SourceModel | FilePath | Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None, colormap: ColormapLike | Colormap | None = None,
    shader: MeshShader | None = None,
) -> MeshChannel: ...


def labelmask(
    obj: MultiChannelObject, source: SourceModel | FilePath | Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: int | None = None, mesh_resolution: int = 0,
    cache_option: FileCacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None, colormap: ColormapLike | Colormap | None = None,
    shader: MeshShader | None = None,
) -> MeshChannel: ...
