"""File selection and calibration shared by scripts and the import panel."""
from pathlib import Path

from ..data_model import DatasetModel, apply_pixel_sizes
from .rescaling import with_default_rescalings
from .sources import get_loader


def read_source_options(path, preferences, *, axes_order=None, metadata=None):
    """Discover lazy source levels once, including configured stride options."""
    loader = get_loader(path)
    if loader is None:
        return []
    native = loader.native_options(path, axes_order=axes_order, metadata=metadata)
    return with_default_rescalings(native, trigger_gib=preferences.rescale_trigger_gib)


def read_options(path, preferences, *, axes_order=None, metadata=None):
    levels = read_source_options(path, preferences, axes_order=axes_order, metadata=metadata)
    options = [DatasetModel(name=level.name, channels=level.sources) for level in levels]
    defaults = [channel.to_channelviz() for channel in preferences.channels]
    for model in options:
        model.apply_viz_defaults(defaults)
    return options


def default_resolution(storage, count):
    return "dynamic" if storage == "IN_RAM" else count - 1


def calibrated_data(channel_data, axes_order=None, *, pixel_size=None, **overrides):
    """Apply only explicit XYZ overrides, preserving the reader's other coefficients."""
    data = channel_data.model_dump(by_alias=True)
    data.update(overrides)
    if pixel_size is not None:
        apply_pixel_sizes(data["affine"], pixel_size)
    if axes_order is not None:
        data["axes_order"] = axes_order.replace("c", "")
        data["source_axes_order"] = axes_order
    cache = channel_data._source_array_cache if data["source_axes_order"] == channel_data.source_axes_order else None
    result = type(channel_data).model_validate(data, context={"source_array": cache})
    if cache is not None:
        result._source_chunk_bytes = channel_data._source_chunk_bytes
    return result


def source_choices(levels, channels):
    """Describe reader indices without retaining arrays in a Blender node."""
    import numpy as np
    from ..handle_blender_structs.units import unit_label_from_value

    scales = {}
    for level in levels:
        shape = dict(zip(level.axes_order, level.data_shape))
        dims = " × ".join(str(shape[axis]) for axis in "xyz" if axis in shape)
        spacing = np.linalg.norm(level.affine_matrix[:3, :3], axis=0)
        step = " × ".join(f"{n:.4g}" for axis, n in zip("xyz", spacing) if axis in shape)
        unit = unit_label_from_value(level.unit) or 'unit'
        scales[str(level.dataset_resolution)] = f"{dims}  ({step} {unit})"
    return {str(c.ix): c.source_name or c.name for c in channels}, scales


def _calibrate(levels, channels, index, cache_option, **overrides):
    data = calibrated_data(levels[index], **overrides)
    data._source_choices = source_choices(levels, channels)
    if cache_option == "IN_RAM":
        data._source_levels = levels
    return data


def select_source(options, index, ix, *, cache_option, **overrides):
    levels = tuple(option.sources[ix] for option in options)
    return _calibrate(levels, options[index].sources, index, cache_option, **overrides)


def select_channel(options, index, ix, *, cache_option, **overrides):
    """Keep the original lazy levels separate from edits to the reference transform."""
    channel = options[index].channels[ix]
    levels = tuple(level.channels[ix].source for level in options)
    data = _calibrate(levels, (c.source for c in options[index].channels), index, cache_option, **overrides)
    return channel.model_copy(update={"source": data})


def file_model(path, channels, preferences, *, cache_option, cache_path, dynamic_scale):
    """Assemble selected channels without reading data or touching the scene."""
    return DatasetModel(
        name=Path(str(path).split("?", 1)[0]).name,
        channels=channels,
        cache_option=cache_option,
        cache_path=str(cache_path or "") if cache_option == "PATH" else "",
        dynamic_scale=dynamic_scale,
        slice_cube_mode=preferences.slice_cube_mode,
    )


def resolve_cache(model):
    """Resolve each source independently, including after edits to the model."""
    from ..io.artifacts import ChannelImportModel
    from ..io.generate import channel_cache_path

    if model.dynamic_scale and model.cache_option != "IN_RAM":
        raise ValueError("Dynamic resolution requires IN_RAM storage")
    for channel in model.channels:
        option = channel.cache_option or model.cache_option
        root = channel.cache_root if channel.cache_option else model.cache_path
        path = channel_cache_path(option, root, channel.data.source)
        if path != channel.cache_path:
            # Prepared imports may still point at an earlier cache directory.
            channel.products = {key: ChannelImportModel() for key in channel.products}
            channel.cache_path = path


def from_file(path, preferences, *, resolution, cache_option, cache_path, axes_order):
    options = read_options(str(path), preferences, axes_order=axes_order)
    if not options:
        raise ValueError(f"No supported dataset found at {path}")
    if resolution is None:
        resolution = default_resolution(cache_option, len(options))
    dynamic = resolution == "dynamic"
    index = 0 if dynamic else resolution
    if type(index) is not int or not 0 <= index < len(options):
        raise ValueError(f"Expected a resolution index from 0 to {len(options) - 1} or 'dynamic'")
    channels = [
        select_channel(options, index, ix, cache_option=cache_option)
        for ix in range(len(options[index].channels))
    ]
    model = file_model(path, channels, preferences, cache_option=cache_option,
                       cache_path=cache_path, dynamic_scale=dynamic)
    if model.dynamic_scale and model.cache_option != "IN_RAM":
        raise ValueError("Dynamic resolution requires IN_RAM storage")
    if cache_option == "PATH" and not cache_path:
        raise ValueError("Choose a cache directory for PATH storage")
    return model
