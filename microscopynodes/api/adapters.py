"""Translate image-style arguments into native calibration and visualization settings."""
from collections.abc import Sequence

import numpy as np
from cmap import Colormap

from ..data_model import SourceModel, ChannelVizModel, Contrast, DatasetModel, Palette, PerChannel


def spatial_affine(
    axes: str, scale: Sequence[float] | None, translate: Sequence[float] | None,
) -> list[list[float]]:
    """Read spatial vectors in array order, skipping time and channel axes."""
    spatial = [axis for axis in axes if axis in "xyz"]

    def xyz(values: Sequence[float], name: str) -> dict[str, float]:
        vector = np.asarray(values, dtype=float)
        if vector.shape != (len(spatial),) or not np.isfinite(vector).all():
            raise ValueError(f"{name} requires {len(spatial)} finite spatial values in array order")
        return dict(zip(spatial, vector))

    sizes = xyz(scale, "scale") if scale is not None else dict.fromkeys(spatial, 1.0)
    xy = (sizes["x"], sizes["y"])
    result = SourceModel.affine_from_pixel_size(
        (*xy, sizes["z"]) if "z" in sizes else xy, axes_order=axes,
    )
    if translate is not None:
        for axis, value in xyz(translate, "translate").items():
            result["xyz".index(axis)][3] = value
    return result


def channel_values(value, count, name):
    """Broadcast scalar settings. A plain contrast curve always applies to every channel."""
    if isinstance(value, PerChannel):
        values = value.values
    elif name == "contrast_limits" or value is None or isinstance(value, (str, Colormap)) or np.isscalar(value):
        return [value] * count
    else:
        values = value
    if len(values) != count:
        raise ValueError(f"{name} requires one value per channel ({count})")
    return values


def apply_visualization_settings(
    model: DatasetModel, *,
    volume: bool | Sequence[bool | None] | None = None,
    surface: bool | Sequence[bool | None] | None = None,
    labelmask: bool | Sequence[bool | None] | None = None,
    emission: bool | Sequence[bool | None] | None = None,
    colormap: Palette | Sequence[Palette | None] | None = None,
    contrast_limits: Contrast | PerChannel[Contrast | None] | None = None,
    opacity: float | Sequence[float | None] | None = None,
) -> None:
    """Override only explicit values after resolving reader and channel defaults."""
    settings = dict(volume=volume, surface=surface, labelmask=labelmask, emission=emission,
                    colormap=colormap, contrast_limits=contrast_limits, opacity=opacity)
    count = len(model.channels)
    overrides = {
        ("cmap" if name == "colormap" else name): channel_values(value, count, name)
        for name, value in settings.items() if value is not None
    }
    if not overrides:
        return
    for i, channel in enumerate(model.channels):
        changes = {key: values[i] for key, values in overrides.items() if values[i] is not None}
        if changes:
            channel.viz = ChannelVizModel.model_validate({**dict(channel.viz), **changes})
