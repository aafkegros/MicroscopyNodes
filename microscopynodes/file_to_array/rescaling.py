import numpy as np

from .arrays import SourceLevel

DEFAULT_RESCALE_VECTORS = (
    (2, 2, 1),
    (2, 2, 2),
    (4, 4, 1),
    (4, 4, 2),
)


def with_default_rescalings(dataset_models, *, trigger_gib=1.0):
    if not dataset_models:
        return []

    source_dataset = dataset_models[-1]
    if _dataset_size_gib(source_dataset) <= trigger_gib:
        return dataset_models

    next_resolution = len(dataset_models)
    rescaled = [
        rescale_dataset(source_dataset, rescale_xyz, next_resolution + ix)
        for ix, rescale_xyz in enumerate(DEFAULT_RESCALE_VECTORS)
    ]
    return dataset_models + rescaled


def rescale_dataset(dataset_model, rescale_xyz, dataset_resolution=None):
    rescale_xyz = normalize_rescale_xyz(rescale_xyz)
    name = _rescaled_name(dataset_model.name, rescale_xyz)
    if isinstance(dataset_model, SourceLevel):
        return SourceLevel(name=name, sources=[
            _rescale_source(source, rescale_xyz, dataset_resolution) for source in dataset_model.sources
        ])
    channels = [ch.model_copy(update={
        "source": _rescale_source(ch.source, rescale_xyz, dataset_resolution),
        "viz": ch.viz.model_copy(),
    }) for ch in dataset_model.channels]
    return dataset_model.model_copy(update={"name": name, "channels": channels})


def rescale_dataset_to_target_shape(dataset_model, target_shape_xyz, dataset_resolution=None):
    rescale_xyz = _rescale_from_target_shape(dataset_model, target_shape_xyz)
    return rescale_dataset(dataset_model, rescale_xyz, dataset_resolution)


def normalize_rescale_xyz(rescale_xyz):
    if len(rescale_xyz) != 3:
        raise ValueError("rescale_xyz must contain x, y, and z factors.")
    normalized = tuple(max(int(value), 1) for value in rescale_xyz)
    return normalized


def _rescale_source(source, rescale_xyz, dataset_resolution):
    data = source.model_copy(deep=False)
    data.min_rescale_xyz = tuple(
        float(existing) * float(new)
        for existing, new in zip(data.min_rescale_xyz, rescale_xyz)
    )
    if data._source_array_cache is not None:
        data._source_array_cache = data._stride_rescale(data._source_array_cache, rescale_xyz)
    data._data_cache = None
    data.affine = _rescale_affine(data.affine, rescale_xyz)
    if dataset_resolution is not None:
        data.dataset_resolution = dataset_resolution

    return data


def _rescale_affine(affine, rescale_xyz):
    matrix = np.array(affine, dtype=float)
    matrix[:3, :3] *= rescale_xyz
    return matrix.tolist()


def _rescale_from_target_shape(dataset_model, target_shape_xyz):
    target_shape_xyz = normalize_rescale_xyz(target_shape_xyz)
    channel_data = next(iter(_sources(dataset_model)))
    shape_xyz = [
        channel_data.data_shape[channel_data.axes_order.find(axis)]
        if axis in channel_data.axes_order else 1
        for axis in "xyz"
    ]
    return tuple(
        max(int(np.ceil(source / target)), 1)
        for source, target in zip(shape_xyz, target_shape_xyz)
    )


def _rescaled_name(name, rescale_xyz):
    suffix = f"downsample x{rescale_xyz[0]} y{rescale_xyz[1]} z{rescale_xyz[2]}"
    if name:
        return f"{name} {suffix}"
    return suffix


def _sources(model):
    return model.sources if isinstance(model, SourceLevel) else model.sources.values()


def _dataset_size_gib(dataset_model):
    return sum(source_size_bytes(source) for source in _sources(dataset_model)) / 2**30


def source_size_bytes(source):
    dtype_size = getattr(source.data_dtype, "itemsize", 4)
    size = dtype_size
    for dim in source.data_shape:
        size *= dim
    return size
