"""Translate image-style arguments into native calibration and visualization settings."""
from collections.abc import Sequence

from os import PathLike

import numpy as np
from cmap import Colormap

from ..models import ChannelVizModel, DatasetModel, SourceModel
from ..models.types import Affine, ColormapLike, Contrast, FilePath, Image, PixelSize, Resolution


def source_model(
    source: SourceModel | FilePath | Image, *, channel: int | None, axes_order: str | None,
    resolution: Resolution | None, pixel_size: PixelSize | None, affine: Affine | None,
    scale: Sequence[float] | None, translate: Sequence[float] | None, unit: str | float | None,
) -> SourceModel:
    """Select and calibrate one source for creation or replacement, independent of its binding."""
    if resolution is not None and resolution != "dynamic" and type(resolution) is not int:
        raise ValueError("Expected a zero-based resolution or 'dynamic'")
    level = resolution if isinstance(resolution, int) else None
    calibrated = any(v is not None for v in (pixel_size, affine, scale, translate, unit))
    if isinstance(source, SourceModel):
        if calibrated or channel is not None or axes_order is not None:
            raise TypeError("Only name, resolution and storage can be supplied with a SourceModel")
        if level is not None and level != source.dataset_resolution:
            raise ValueError("Pass a file path to select a different SourceModel resolution")
        return source

    index = 0 if channel is None else channel
    if isinstance(source, (str, PathLike)):
        if calibrated:
            raise TypeError("File sources use the reader's calibration")
        return SourceModel.from_file(source, channel=index, axes_order=axes_order, resolution=level)
    if not isinstance(source, Image):
        raise TypeError("Pass a file, array or SourceModel. Use an existing import's .o.grid directly.")
    if level not in (None, 0):
        raise TypeError("An array has only resolution 0")
    if scale is not None or translate is not None:
        from ..file_to_array.arrays import array_axes

        if pixel_size is not None or affine is not None:
            raise ValueError("Use scale and translate separately from pixel_size or affine")
        affine = spatial_affine(array_axes(source, axes_order), scale, translate)
    return SourceModel.from_array(source, channel=index, axes_order=axes_order,
                                  pixel_size=pixel_size, affine=affine, unit="µm" if unit is None else unit)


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
    """Expand a shared setting or require one explicit entry for each channel."""
    shared_range = (
        name == "contrast_limits" and isinstance(value, tuple)
        and len(value) == 2 and all(np.isscalar(bound) for bound in value)
    )
    if shared_range or isinstance(value, (str, Colormap)) or np.isscalar(value):
        return [value] * count
    if not isinstance(value, (Sequence, np.ndarray)) or len(value) != count:
        raise ValueError(f"{name} requires one value per channel ({count})")
    return value


def apply_visualization_settings(
    model: DatasetModel, *,
    volume: bool | Sequence[bool | None] | None = None,
    surface: bool | Sequence[bool | None] | None = None,
    iso_threshold: float | Sequence[float | None] | None = None,
    labelmask: bool | Sequence[bool | None] | None = None,
    emission: bool | Sequence[bool | None] | None = None,
    colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
    contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
    opacity: float | Sequence[float | None] | None = None,
) -> None:
    """Override only explicit values after resolving reader and channel defaults."""
    settings = dict(
        volume=volume, surface=surface, iso_threshold=iso_threshold, labelmask=labelmask,
        emission=emission, colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
    )
    count = len(model.channels)
    overrides = {
        ("cmap" if name == "colormap" else name): channel_values(value, count, name)
        for name, value in settings.items() if value is not None
    }
    if not overrides:
        return
    for i, channel in enumerate(model.channels):
        changes = {key: values[i] for key, values in overrides.items() if values[i] is not None}
        # cmap's Pydantic parser treats dictionaries as serialized colormaps.
        # Its constructor also accepts position-to-color mappings and other gradients.
        if "cmap" in changes and not isinstance(changes["cmap"], Colormap):
            changes["cmap"] = Colormap(changes["cmap"])
        if changes:
            channel.viz = ChannelVizModel.model_validate({**dict(channel.viz), **changes})
