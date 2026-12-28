"""Split file levels and in-memory arrays into calibrated, lazy sources."""
from collections.abc import Sequence
from uuid import uuid4

import dask.array as da
import numpy as np
from pydantic import BaseModel

from ..models import SourceModel
from ..models.types import Affine, FilePath, Image, PixelSize


def take_index(imgdata, indices, dim, axes_order):
    if dim in axes_order:
        return da.take(imgdata, indices=indices, axis=axes_order.index(dim))
    return imgdata


def len_axis(dim, axes_order, shape):
    return shape[axes_order.index(dim)] if dim in axes_order else 1


def to_xyz(arr, axes_order):
    """Reorder a computed frame to XYZ, adding missing spatial axes."""
    if "t" in axes_order:
        arr = np.squeeze(arr, axis=axes_order.index("t"))
        axes_order = axes_order.replace("t", "")
    for dim in "xyz":
        if dim not in axes_order:
            arr = np.expand_dims(arr, axis=0)
            axes_order = dim + axes_order
    return np.moveaxis(arr, [axes_order.index(dim) for dim in "xyz"], [0, 1, 2]).copy()


def array_axes(data: Image, axes_order: str | None, channel_axis: int | None = None) -> str:
    """Infer YX, ZYX or TCZYX, honoring an explicit channel position."""
    if not isinstance(data, (np.ndarray, da.Array)):
        raise TypeError("Expected a NumPy or Dask array")
    if any(not np.isfinite(n) or n <= 0 for n in data.shape):
        raise ValueError("Array dimensions must have known, positive lengths")
    if channel_axis is not None:
        if not isinstance(channel_axis, (int, np.integer)) or not -data.ndim <= channel_axis < data.ndim:
            raise ValueError("channel_axis must index an array dimension")
        channel_axis %= data.ndim
    if axes_order is None:
        if data.ndim == 5:
            axes = "tzyx"
            if channel_axis is None:
                channel_axis = 1
        else:
            axes = {2: "yx", 3: "zyx"}.get(data.ndim - int(channel_axis is not None))
        if axes is None:
            raise ValueError("Specify axes_order for layouts other than YX, ZYX or TCZYX")
        if channel_axis is not None:
            axes = axes[:channel_axis] + "c" + axes[channel_axis:]
        return axes
    axes = axes_order.lower()
    if len(axes) != data.ndim or not {"x", "y"} <= set(axes):
        raise ValueError("axes_order must match the array rank and include X and Y")
    if channel_axis is not None and axes[channel_axis] != "c":
        raise ValueError("channel_axis disagrees with axes_order")
    return axes


def array_sources(
    data: Image, *, axes_order: str | None = None,
    pixel_size: PixelSize | None = None, affine: Affine | None = None,
    unit: str | float = "µm", channel_names: Sequence[str] = (),
    source: FilePath | None = None, dataset_resolution: int = 0,
    internal_path: str | None = None,
) -> list[SourceModel]:
    """Build lazy channels with XYZ pixel sizes or a homogeneous XYZ affine.

    Defaults are YX, ZYX and TCZYX for 2D, 3D and 5D arrays. File readers supply a
    reopenable source and may provide partial labels from their metadata.
    """
    axes = array_axes(data, axes_order)
    if pixel_size is not None and affine is not None:
        raise ValueError("Supply either pixel_size or affine")
    if affine is None:
        transform = SourceModel.affine_from_pixel_size(
            1.0 if pixel_size is None else pixel_size, axes_order=axes,
        )
    else:
        transform = np.asarray(affine, dtype=float).tolist()
    count = data.shape[axes.index("c")] if "c" in axes else 1
    if source is None and (isinstance(channel_names, str) or len(channel_names) not in (0, count)):
        raise ValueError(f"channel_names requires one name per channel ({count})")
    array = data if isinstance(data, da.Array) else da.from_array(data, chunks="auto")
    uri = str(source) if source is not None else f"array://{uuid4().hex}"
    channels = []
    for ix in range(count):
        channel_data = SourceModel.model_validate({
            "source_name": channel_names[ix] if ix < len(channel_names) else None,
            "ix": ix, "source": uri, "source_axes_order": axes,
            "axes_order": axes.replace("c", ""), "affine": transform, "unit": unit,
            "dataset_resolution": dataset_resolution, "internal_path": internal_path,
        }, context={"source_array": array})
        channels.append(channel_data)
    return channels


class SourceLevel(BaseModel):
    """Lazy data from a single reader resolution, before any display choices."""
    name: str | None = None
    sources: list[SourceModel]

    @classmethod
    def from_array(cls, data, *, name=None, **options):
        return cls(name=name, sources=array_sources(data, **options))
