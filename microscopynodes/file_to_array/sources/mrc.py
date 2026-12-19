"""Real-valued MRC2014 maps and stacks, read in bounded slices."""
from pathlib import Path
import struct

import dask.array as da
import numpy as np


class MrcLoader:
    suffixes = (".mrc", ".mrcs", ".map", ".rec", ".st", ".ccp4")
    modes = {0: "i1", 1: "i2", 2: "f4", 6: "u2", 12: "f2"}

    def metadata(self, input_file):
        path = Path(input_file)
        with path.open("rb") as stream:
            header = stream.read(1024)
        if len(header) != 1024:
            raise ValueError("Incomplete MRC header")
        endian = ">" if header[212:214] == b"\x11\x11" else "<"
        nx, ny, nz, mode, *starts, mx, my, mz = struct.unpack_from(endian + "10i", header)
        cell = struct.unpack_from(endian + "3f", header, 40)
        mapping = struct.unpack_from(endian + "3i", header, 64)
        space_group, extended = struct.unpack_from(endian + "2i", header, 88)
        origin = struct.unpack_from(endian + "3f", header, 196)
        if mode not in self.modes:
            raise ValueError(f"Unsupported MRC mode {mode} (expected real-valued voxels)")
        if min(nx, ny, nz) <= 0 or extended < 0:
            raise ValueError("Invalid MRC dimensions or extended header")
        dtype = np.dtype(endian + self.modes[mode])
        offset = 1024 + extended
        if path.stat().st_size < offset + nx * ny * nz * dtype.itemsize:
            raise ValueError("Truncated MRC voxel data")

        if mapping == (0, 0, 0):
            mapping = (1, 2, 3)
        if sorted(mapping) != [1, 2, 3]:
            raise ValueError("Invalid MRC column, row and section axes")
        axes = "".join("xyz"[i - 1] for i in reversed(mapping))
        shape = (nz, ny, nx)
        if 401 <= space_group <= 630:
            if mz <= 0 or nz % mz or mapping[2] != 3:
                raise ValueError("Invalid MRC volume stack")
            shape = (nz // mz, mz, ny, nx)
            axes = "t" + axes
        elif path.suffix.lower() == ".mrcs" and mapping[2] == 3:
            axes = "t" + axes[1:]

        sizes = [length / n if n > 0 and length > 0 else 1.
                 for length, n in zip(cell, (mx, my, mz))]
        affine = np.diag([*sizes, 1.])
        if any(origin):
            affine[:3, 3] = origin
        else:
            for axis, start in zip(mapping, starts):
                affine[axis - 1, 3] = start * sizes[axis - 1]
        return dict(axes_order=axes, unit="angstrom", affine=affine.tolist(),
                    shape=shape, dtype=dtype, offset=offset)

    def open_array(self, source, internal_path=None, *, metadata=None):
        info = metadata or self.metadata(source)
        # Wrapping the mapping prevents Dask from copying or hashing the whole file.
        volume = _MappedVolume(source, info)
        chunks = tuple(1 if axis == "t" else min(size, 128)
                       for axis, size in zip(info["axes_order"], volume.shape))
        return da.from_array(volume, chunks=chunks, name=False, asarray=False)

    def native_options(self, input_file, axes_order=None, unit=None, metadata=None):
        from ...data_model import DatasetModel

        info = metadata or self.metadata(input_file)
        return [DatasetModel.from_array(
            self.open_array(input_file, metadata=info),
            name=Path(input_file).name, source=input_file,
            axes_order=axes_order or info["axes_order"], affine=info["affine"],
            unit=unit if unit is not None else info["unit"],
        )]


class _MappedVolume:
    def __init__(self, path, info):
        self.shape = info["shape"]
        self.ndim = len(self.shape)
        self.dtype = info["dtype"]
        self.array = np.memmap(path, mode="r", dtype=self.dtype,
                               offset=info["offset"], shape=self.shape)

    def __getitem__(self, key):
        return np.asarray(self.array[key])
