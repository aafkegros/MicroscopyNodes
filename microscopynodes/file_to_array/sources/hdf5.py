"""Local BigDataViewer and Imaris pyramids, exposed as TCZYX arrays."""
from pathlib import Path
from xml.etree import ElementTree

import dask.array as da
import numpy as np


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
    ndim = 3

    def __init__(self, dataset, shape):
        self.filename = dataset.file.filename
        self.path = dataset.name
        self.shape = shape
        self.dtype = dataset.dtype

    def __getitem__(self, index):
        import h5py

        with h5py.File(self.filename, "r") as file:
            return file[self.path][index]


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
            volume = _Volume(dataset, size)
            chunks = dataset.chunks or tuple(min(n, 128) for n in size)
            array = da.from_array(volume, chunks=chunks, name=False,
                                  meta=np.empty((0, 0, 0), dtype=volume.dtype))
            if not imaris and dataset.dtype.kind == "i" and dataset.dtype.itemsize == 2:
                # Legacy BDV writes unsigned intensities into signed shorts.
                if _attr(file.get(path.split("/")[1]), "dataType", "uint16").lower() == "uint16":
                    array = array.astype("uint16")
            channels.append(array)
        frames.append(da.stack(channels))
    return da.stack(frames)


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
        options.append(_option(level, array, extent / array.shape[-3:][::-1], origin))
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
        options.append(_option(level, array, factors * spacing))
    return names, unit, options
