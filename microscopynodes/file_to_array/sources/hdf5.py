"""Local BigDataViewer and Imaris pyramids, exposed as TCZYX arrays."""
from itertools import product
from math import prod
from pathlib import Path
from xml.etree import ElementTree

import dask.array as da
import numpy as np

from .chunks import read_chunks

LZ4_FILTER = 32004
SHUFFLE_FILTER = 2


def _numbered(group, prefix):
    return [key for _, key in sorted(
        (int(key[len(prefix):]), key) for key in group
        if key.startswith(prefix) and key[len(prefix):].isdigit()
    )]


def _attr(group, name, default=""):
    if group is None or name not in group.attrs:
        return default
    value = group.attrs[name]
    # Imaris stores strings as arrays of individual bytes.
    if isinstance(value, np.ndarray):
        value = value.tobytes() if value.dtype.kind == "S" else value.item()
    if isinstance(value, bytes):
        return value.rstrip(b"\0").decode("utf-8", errors="replace")
    return str(value)


class _Volume:
    """Keep only a file and dataset path in the graph, never a live HDF5 handle."""
    def __init__(self, dataset, shape, unsigned):
        import h5py

        self.filename = dataset.file.filename
        self.path = dataset.name
        self.shape = shape
        self.dtype = np.dtype("u2") if unsigned else dataset.dtype
        self.chunks = dataset.chunks or tuple(min(n, 128) for n in shape)
        props = dataset.id.get_create_plist()
        filters = tuple(props.get_filter(i)[0] for i in range(props.get_nfilters()))
        self.raw_filters = ()
        if LZ4_FILTER in filters and not h5py.h5z.filter_avail(LZ4_FILTER):
            if filters not in ((LZ4_FILTER,), (SHUFFLE_FILTER, LZ4_FILTER)):
                raise ValueError(f"Unsupported HDF5 filter combination {filters} at {self.path}")
            self.raw_filters = filters

    def read(self, index):
        import h5py

        with h5py.File(self.filename, "r") as file:
            dataset = file[self.path]
            if not self.raw_filters:
                return dataset[index].astype(self.dtype, copy=False)

            # The fallback decoder needs each physical chunk, even when a
            # Dask task reads several chunks or the image ends inside one.
            out = np.empty(tuple(s.stop - s.start for s in index), dtype=self.dtype)
            offsets = [range(s.start // n * n, s.stop, n) for s, n in zip(index, self.chunks)]
            for start in product(*offsets):
                block = self._lz4_chunk(dataset, start)
                overlap = [(max(s.start, a), min(s.stop, a + n))
                           for s, a, n in zip(index, start, self.chunks)]
                src = tuple(slice(lo - a, hi - a) for (lo, hi), a in zip(overlap, start))
                dst = tuple(slice(lo - s.start, hi - s.start) for (lo, hi), s in zip(overlap, index))
                out[dst] = block[src]
            return out

    def _lz4_chunk(self, dataset, start):
        import imagecodecs

        chunks = self.chunks
        filters = self.raw_filters
        if dataset.id.get_chunk_info_by_coord(start).size == 0:
            return np.broadcast_to(dataset.fillvalue, chunks)
        mask, raw = dataset.id.read_direct_chunk(start)

        # A set bit means the writer skipped that filter for this chunk.
        nbytes = prod(chunks) * self.dtype.itemsize
        if not mask & (1 << (len(filters) - 1)):
            raw = imagecodecs.lz4h5_decode(raw, out=nbytes)
        if len(raw) != nbytes:
            raise ValueError(f"Invalid LZ4 chunk size in {self.path} at {start}")
        if SHUFFLE_FILTER in filters and not mask & 1 and self.dtype.itemsize > 1:
            planes = np.frombuffer(raw, dtype="u1").reshape(self.dtype.itemsize, -1)
            raw = planes.T.copy()
        return np.frombuffer(raw, dtype=dataset.dtype).reshape(chunks)


def _read_block(volumes, spatial_chunks, output_dtype, block_id=None):
    t, c, *zyx = block_id
    volume = volumes[t][c]
    index = tuple(slice(i * n, min((i + 1) * n, size))
                  for i, n, size in zip(zyx, spatial_chunks, volume.shape))
    return volume.read(index).astype(output_dtype, copy=False)[None, None]


def _stack(file, paths, *, imaris=False):
    frames = []
    shape = None
    for row in paths:
        channels = []
        for path in row:
            if path not in file:
                raise ValueError(f"Missing HDF5 image {path}")
            dataset = file[path]
            if dataset.ndim != 3 or dataset.dtype.kind not in "iuf":
                raise ValueError(f"Expected a real ZYX volume at {path}")
            size = dataset.shape
            if imaris:
                # The last chunk may include padding outside the image.
                size = tuple(int(_attr(dataset.parent, f"ImageSize{axis}", n))
                             for axis, n in zip("ZYX", dataset.shape))
            if any(n <= 0 or n > limit for n, limit in zip(size, dataset.shape)):
                raise ValueError(f"Invalid image dimensions at {path}")
            if shape is not None and size != shape:
                raise ValueError(f"Timepoints and channels must share a grid at {path}")
            shape = size
            # Legacy BDV writes unsigned intensities into signed shorts.
            unsigned = (not imaris and dataset.dtype.kind == "i" and dataset.dtype.itemsize == 2
                        and _attr(file.get(path.split("/")[1]), "dataType", "uint16").lower() == "uint16")
            channels.append(_Volume(dataset, size, unsigned))
        frames.append(channels)

    # da.stack materializes a task per chunk twice (channels, then time).
    # A single block_id layer selects the right volume only at read time.
    dtype = np.result_type(*(v.dtype for row in frames for v in row))
    full_shape = (len(frames), len(frames[0]), *shape)
    chunks = read_chunks(full_shape, (1, 1, *frames[0][0].chunks), dtype.itemsize, "tczyx")
    return da.map_blocks(
        _read_block, volumes=frames, spatial_chunks=chunks[2:], output_dtype=dtype,
        chunks=da.core.normalize_chunks(chunks, shape=full_shape),
        dtype=dtype, meta=np.empty((0,) * 5, dtype=dtype),
    )


def _option(level, array, sizes, origin=(0, 0, 0)):
    if not np.all(np.isfinite(sizes)) or min(sizes) <= 0:
        raise ValueError("Invalid HDF5 voxel spacing")
    affine = np.diag([*sizes, 1.])
    affine[:3, 3] = origin
    return dict(path=level, array=array, affine=affine.tolist())


class Hdf5Loader:
    suffixes = (".h5", ".hdf5", ".hdf", ".xml", ".ims")

    def metadata(self, input_file, internal_path=None):
        import h5py

        path = Path(input_file)
        xml = None
        if path.suffix.lower() == ".xml":
            xml = ElementTree.parse(path)
            ref = xml.findtext(".//ImageLoader/hdf5")
            if not ref:
                raise ValueError("Expected a BigDataViewer XML with an HDF5 image loader")
            path = path.parent / xml.findtext("BasePath", ".").strip() / ref.strip()
        with h5py.File(path, "r") as file:
            if "DataSet" in file:
                names, unit, options = _imaris(file, internal_path)
            else:
                if xml is None and path.with_suffix(".xml").is_file():
                    xml = ElementTree.parse(path.with_suffix(".xml"))
                names, unit, options = _bdv(file, xml, internal_path)
        if not options:
            raise ValueError(f"No matching image resolution in {path.name}")
        return dict(axes_order="tczyx", ch_names=names, unit=unit, options=options)

    def open_array(self, source, internal_path=None):
        return self.metadata(source, internal_path)["options"][0]["array"]

    def native_options(self, input_file, axes_order=None, unit=None, metadata=None):
        from ...data_model import DatasetModel

        info = metadata or self.metadata(input_file)
        return [
            DatasetModel.from_array(
                option["array"], name=f"{Path(input_file).name}:{option['path']}",
                source=input_file, axes_order=axes_order or info["axes_order"],
                affine=option["affine"], unit=unit if unit is not None else info["unit"],
                channel_names=info["ch_names"], dataset_resolution=index,
                internal_path=option["path"],
            )
            for index, option in enumerate(info["options"])
        ]


def _imaris(file, selected):
    data = file["DataSet"]
    image = file.get("DataSetInfo/Image")
    unit = _attr(image, "Unit", "um")
    origin = np.array([float(_attr(image, f"ExtMin{i}", 0)) for i in range(3)])
    options = []
    names = []
    layout = None
    for level in _numbered(data, "ResolutionLevel "):
        times = _numbered(data[level], "TimePoint ")
        if not times:
            raise ValueError(f"No Imaris timepoints at {level}")
        channels = _numbered(data[level][times[0]], "Channel ")
        if not channels:
            raise ValueError(f"No Imaris channels at {level}")
        if any(_numbered(data[level][t], "Channel ") != channels for t in times):
            raise ValueError(f"Inconsistent Imaris channels at {level}")
        if layout is None:
            layout = times, channels
            names = [_attr(file.get(f"DataSetInfo/{ch}"), "Name", ch) for ch in channels]
            first = data[level][times[0]][channels[0]]
            reference = [int(_attr(first, f"ImageSize{axis}", n))
                         for axis, n in zip("XYZ", first["Data"].shape[::-1])]
            end = [float(_attr(image, f"ExtMax{i}", origin[i] + reference[i])) for i in range(3)]
            extent = end - origin
        elif layout != (times, channels):
            raise ValueError("Imaris levels must share timepoints and channels")
        if selected is not None and level != selected:
            continue
        paths = [[f"DataSet/{level}/{time}/{ch}/Data" for ch in channels] for time in times]
        array = _stack(file, paths, imaris=True)
        # Imaris ExtMin/ExtMax describe the outer faces, not sample centers.
        sizes = extent / array.shape[-3:][::-1]
        options.append(_option(level, array, sizes, origin + sizes / 2))
    return names, unit, options


def _bdv(file, xml, selected):
    times = _numbered(file, "t")
    setups = _numbered(file[times[0]], "s") if times else []
    if not setups:
        raise ValueError("Expected BigDataViewer HDF5 or Imaris image data")
    if any(_numbered(file[time], "s") != setups for time in times):
        raise ValueError("BigDataViewer timepoints must share the same setups")
    views = {} if xml is None else {
        int(view.findtext("id")): view for view in xml.findall(".//ViewSetup")
    }
    names = []
    calibration = set()
    for setup in setups:
        view = views.get(int(setup[1:]))
        names.append(view.findtext("name") if view is not None else setup)
        if view is not None and view.find("voxelSize") is not None:
            size = tuple(map(float, view.findtext("voxelSize/size").split()))
            calibration.add((view.findtext("voxelSize/unit"), size))
    if len(calibration) > 1:
        raise ValueError("BigDataViewer setups must have matching voxel sizes")
    unit, spacing = next(iter(calibration), (None, (1., 1., 1.)))
    first = file[times[0]][setups[0]]
    levels = _numbered(first, "")
    resolutions = file.get(f"{setups[0]}/resolutions")
    for setup in setups[1:]:
        other = file.get(f"{setup}/resolutions")
        if other is not None and resolutions is not None and not np.array_equal(other, resolutions):
            raise ValueError("BigDataViewer setups must share the same resolutions")
    options = []
    for level in levels:
        if selected is not None and level != selected:
            continue
        paths = [[f"{time}/{setup}/{level}/cells" for setup in setups] for time in times]
        array = _stack(file, paths)
        if resolutions is None:
            factors = np.divide(first[levels[0]]["cells"].shape[::-1], array.shape[-3:][::-1])
        else:
            factors = resolutions[int(level)]
        # A downsampled BDV voxel is centered over its source block.
        sizes = factors * spacing
        options.append(_option(level, array, sizes, (sizes - spacing) / 2))
    return names, unit, options
