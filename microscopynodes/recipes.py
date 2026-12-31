"""Build a volume, isosurface or label mesh inside a multichannel object edit.

Each call creates its own import and returns a channel you can wire immediately.
The edit binds data and fills automatic settings when it closes successfully.
To share one import between outputs, call `obj.import_grid()` once and connect
its grid to multiple channels with `obj.add_channel()`.

A `SourceModel` supplies its own channel and calibration. Files use reader
calibration. Arrays accept XYZ `pixel_size`, a 4×4 `affine`, or `scale` and
`translate` in array order. An array has only level 0. Grid and label imports
accept `"dynamic"` in RAM.
"""
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from typing import Literal, overload

from cmap import Colormap

from .objects.channels import MeshChannel, VolumeChannel
from .objects.multichannel import MultiChannelObject
from .importing.recipes import build_channel, initialize_channel
from .models import MeshShader, SourceModel, VolumeShader
from .models.names import unique_channel_name
from .models.types import (
    Affine, CacheOption, ColormapLike, FilePath, Image, PixelSize, Resolution,
)

__all__ = ["volume", "surface", "labelmask"]


def __dir__() -> list[str]:
    return sorted(__all__)


def _recipe(obj, source, kind, name, shader, colormap, *, threshold=None, **options):
    session = obj._editing
    expected = VolumeShader if kind == "volume" else MeshShader
    if shader is None:
        shader = expected()
    if not isinstance(shader, expected):
        raise TypeError(f"Expected {expected.__name__} for {kind}")
    if colormap is not None:
        shader = replace(shader, colormap=colormap)

    # Keep configured source names distinct from display names. For a bare input
    # reserve the same label in both mappings, including after a custom output.
    label = None if isinstance(source, SourceModel) else name
    if kind == "labelmask":
        raw = obj.import_labelmask(source, name=label, **options)
        socket = raw.o.geometry.socket
    else:
        raw = obj.import_grid(source, name=label, **options)
        socket = raw.o.grid.socket

    node = raw.node
    item = session._pending[node]
    display = name if isinstance(source, SourceModel) and name is not None else item.name
    # Retrying an interrupted import can return an already wired Blender node.
    entry = obj.channels.get(display)
    if entry is None or entry._raw_import != node:
        if entry is not None and display == item.name:
            display = unique_channel_name(display, set(obj.channels) | set(obj.sources))
            item.name = node.label = display
        entry = build_channel(obj, node, socket, kind, display, shader, threshold=threshold)
    session._initializers[node] = partial(initialize_channel, entry, node, kind, shader, threshold)
    return entry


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


def volume(
    obj: MultiChannelObject, source: SourceModel | FilePath | Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None, colormap: ColormapLike | Colormap | None = None,
    shader: VolumeShader | None = None,
) -> VolumeChannel:
    """Add a volume with an Include control, a histogram and data-dependent shading limits.

    Call inside an object edit. The returned channel can be wired immediately.
    Source data and automatic defaults are applied when the edit closes.
    """
    return _recipe(obj, source, "volume", name, shader, colormap,
                   channel=channel, axes_order=axes_order, resolution=resolution,
                   cache_option=cache_option, cache_path=cache_path, pixel_size=pixel_size,
                   affine=affine, scale=scale, translate=translate, unit=unit)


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


def surface(
    obj: MultiChannelObject, source: SourceModel | FilePath | Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None, iso_threshold: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None, colormap: ColormapLike | Colormap | None = None,
    shader: MeshShader | None = None,
) -> MeshChannel:
    """Add an isosurface with Include and Threshold controls. Omit iso_threshold for automatic selection.

    Call inside an object edit. The returned channel can be wired immediately.
    Source data and automatic defaults are applied when the edit closes.
    """
    if iso_threshold is not None and not 0 <= iso_threshold <= 1.001:
        raise ValueError("Expected iso_threshold between 0 and 1.001")
    return _recipe(obj, source, "surface", name, shader, colormap, threshold=iso_threshold,
                   channel=channel, axes_order=axes_order, resolution=resolution,
                   cache_option=cache_option, cache_path=cache_path, pixel_size=pixel_size,
                   affine=affine, scale=scale, translate=translate, unit=unit)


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


def labelmask(
    obj: MultiChannelObject, source: SourceModel | FilePath | Image, *,
    name: str | None = None, channel: int | None = None, axes_order: str | None = None,
    resolution: Resolution | None = None, mesh_resolution: int = 0,
    mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
    reduction_factor: int | None = None, max_error: float | None = None,
    cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
    unit: str | float | None = None, colormap: ColormapLike | Colormap | None = None,
    shader: MeshShader | None = None,
) -> MeshChannel:
    """Add integer label instances colored by object ID using the holder storage by default.

    Call inside an object edit. The returned channel can be wired immediately.
    Source data and automatic defaults are applied when the edit closes.
    """
    return _recipe(obj, source, "labelmask", name, shader, colormap, mesh_resolution=mesh_resolution,
                   mesher=mesher, adaptivity=adaptivity, reduction_factor=reduction_factor, max_error=max_error,
                   channel=channel, axes_order=axes_order, resolution=resolution,
                   cache_option=cache_option, cache_path=cache_path, pixel_size=pixel_size,
                   affine=affine, scale=scale, translate=translate, unit=unit)
