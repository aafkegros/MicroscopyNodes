from collections.abc import Sequence
from typing import Literal, overload

from cmap import Colormap, ColormapLike
from .models import Affine, Cache as CacheOption, Path as FilePath, Image, PixelSize, Resolution, SourceModel
from .scene import MeshChannel, VolumeChannel, MultiChannelObject
from .shader import VolumeShader, MeshShader


@overload
def volume(
    obj: MultiChannelObject, source: SourceModel, *,
    name: str | None = None,
    resolution: Resolution | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: VolumeShader | None = None,
) -> VolumeChannel: ...


@overload
def volume(
    obj: MultiChannelObject, source: FilePath, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: VolumeShader | None = None,
) -> VolumeChannel: ...


@overload
def volume(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: VolumeShader | None = None,
) -> VolumeChannel: ...


@overload
def volume(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    affine: Affine | None = None, unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: VolumeShader | None = None,
) -> VolumeChannel: ...


@overload
def volume(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: VolumeShader | None = None,
) -> VolumeChannel: ...


@overload
def surface(
    obj: MultiChannelObject, source: SourceModel, *,
    name: str | None = None,
    resolution: Resolution | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def surface(
    obj: MultiChannelObject, source: FilePath, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def surface(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def surface(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    affine: Affine | None = None, unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def surface(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def labelmask(
    obj: MultiChannelObject, source: SourceModel, *,
    name: str | None = None,
    resolution: Resolution | None = None, mesh_resolution: int = 0,
    mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
    reduction_factor: int | None = None, max_error: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def labelmask(
    obj: MultiChannelObject, source: FilePath, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None, mesh_resolution: int = 0,
    mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
    reduction_factor: int | None = None, max_error: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def labelmask(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None, mesh_resolution: int = 0,
    mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
    reduction_factor: int | None = None, max_error: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def labelmask(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None, mesh_resolution: int = 0,
    mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
    reduction_factor: int | None = None, max_error: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    affine: Affine | None = None, unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...


@overload
def labelmask(
    obj: MultiChannelObject, source: Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Literal[0, "dynamic"] | None = None, mesh_resolution: int = 0,
    mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
    reduction_factor: int | None = None, max_error: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None,
    colormap: ColormapLike | Colormap | None = None, shader: MeshShader | None = None,
) -> MeshChannel: ...
