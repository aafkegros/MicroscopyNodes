"""Single-position Nikon ND2 images, with one Dask block per plane or tile."""
from pathlib import Path

import dask.array as da
from dask.utils import SerializableLock
import numpy as np


def _read_block(reader, lock, frame_shape, block_info=None):
    info = block_info[None]
    n = len(frame_shape)
    index = np.ravel_multi_index(info["chunk-location"][:n], frame_shape) if n else 0
    y, x = (slice(*bounds) for bounds in info["array-location"][-2:])
    # read_frame can return a view into an mmap. Copy only the requested
    # region before closing it. Reuse the parsed chunk map on later reads.
    with lock, reader:
        frame = reader.read_frame(int(index))
        if reader.components_per_channel == 3:
            frame = np.moveaxis(frame, -1, -3)
        return frame[..., y, x].copy().reshape(info["chunk-shape"])


def _channel_names(reader):
    channels = reader.metadata.channels or []
    names = [ch.channel.name or "" for ch in channels]
    if reader.components_per_channel == 3:
        colors = ("Red", "Green", "Blue")
        if len(names) <= 1:
            return colors
        return [f"{name} {color}" for name in names for color in colors]
    return names


class Nd2Loader:
    suffixes = (".nd2",)

    def metadata(self, input_file):
        import nd2

        with nd2.ND2File(input_file) as reader:
            sizes = reader.sizes
            if sizes.get("P", 1) > 1:
                raise ValueError(f"ND2 contains {sizes['P']} positions. Only single-position ND2 is supported.")
            unknown = set(sizes) - set("TZCYXS")
            if unknown:
                raise ValueError(f"Unsupported ND2 axes: {', '.join(sorted(unknown))}")
            if min(sizes.get("X", 0), sizes.get("Y", 0)) <= 0:
                raise ValueError("Invalid or missing ND2 image dimensions")
            if reader.components_per_channel not in (1, 3):
                raise ValueError("ND2 requires monochrome or RGB channels")

            # Nikon stores one frame per combination of acquisition loops.
            loops = [axis for axis in sizes if axis in "TZ"]
            frame_shape = tuple(sizes[axis] for axis in loops)
            count = sizes.get("C", 1) * sizes.get("S", 1)
            axes = "".join(loops).lower() + ("c" if count > 1 else "") + "yx"
            shape = frame_shape + ((count,) if count > 1 else ()) + (sizes["Y"], sizes["X"])
            chunks = (1,) * len(loops) + shape[len(loops):]
            if not reader.is_legacy and not reader.attributes.compressionType:
                # A single uncompressed slide can exceed 2 GB. Its frame is
                # memory-mapped, whereas compressed planes decode as a whole.
                chunks = chunks[:-2] + tuple(min(n, 1024) for n in shape[-2:])
            array = da.map_blocks(
                _read_block, reader=reader, lock=SerializableLock(), frame_shape=frame_shape,
                chunks=da.core.normalize_chunks(chunks, shape=shape), dtype=reader.dtype,
                meta=np.empty((0,) * len(shape), dtype=reader.dtype),
            )
            spacing = [v if np.isfinite(v) and v > 0 else 1.0 for v in reader.voxel_size()]
            return dict(array=array, axes_order=axes, ch_names=_channel_names(reader),
                        affine=np.diag([*spacing, 1.]).tolist(), unit="um")

    def open_array(self, source, internal_path=None):
        return self.metadata(source)["array"]

    def native_options(self, input_file, axes_order=None, unit=None, metadata=None):
        from ...data_model import DatasetModel

        info = metadata or self.metadata(input_file)
        return [DatasetModel.from_array(
            info["array"], name=Path(input_file).name, source=input_file,
            axes_order=axes_order or info["axes_order"], affine=info["affine"],
            unit=unit if unit is not None else info["unit"], channel_names=info["ch_names"],
        )]
