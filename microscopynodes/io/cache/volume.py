import bpy
import itertools
from pathlib import Path
import time
import numpy as np
import dask

from .artifacts import file_revision
from .base import DataIO
from ..arrays import len_axis, to_xyz
from ..histogram import NR_HIST_BINS, volume_histogram, volume_metadata
from ...handle_blender_structs.progress_handling import log


MIN_MASKED_CHUNK_SIZE_XYZ = (256, 256, 128)


class VolumeIO(DataIO):
    VDB_TEMPLATE = Path("{cache_dir}") / "{dataset_hash}" / "{scale}" / "mask_{masked}_c{channel_ix}_t{t}.vdb"

    def generate_file_constructors(self, ch):
        file_constructors = []
        revision = file_revision(ch.data.source)
        template = self.VDB_TEMPLATE
        if revision:
            template = template.with_name(f"{revision}_{template.name}")
        masked = str(time.time_ns()) if ch.data.mask is not None else "False"
        for t in range(ch.data.frame_start, min(ch.data.frame_end + 1, len_axis("t", ch.data.axes_order, ch.data.data.shape))):
            file_constructors.append({
                **self.base_constructor(ch),
                "scale": ch.data.dataset_resolution,
                "masked": masked,
                "t": t,
                "channel_ix": ch.data.ix,
                "template_str": str(template),
            })
        return file_constructors

    def cached(self, constructor):
        path = Path(constructor["template_str"].format(**constructor))
        hist = path.with_suffix(".npz")
        return all(p.is_file() and p.stat().st_size > 0 for p in (path, hist))

    def export_ch(self, ch, file_constructors):
        missing = [c for c in file_constructors if ch.force_remaking_files or not self.cached(c)]
        if not missing:
            return
        data_min, data_max = self.get_data_range(ch)
        original_max = max(abs(data_min), abs(data_max)) or 1.0
        hist_range = (-1.0, 1.0) if data_min < 0 else (0.0, 1.0)

        for constructor in missing:
            vdbfname = Path(constructor["template_str"].format(**constructor))
            histfname = vdbfname.with_suffix(".npz")
            vdbfname.parent.mkdir(parents=True, exist_ok=True)

            vdbfname.unlink(missing_ok=True)
            histfname.unlink(missing_ok=True)
            log(f"loading volume {Path(vdbfname).stem}")
            if ch.data.mask is None:
                arr = ch.data.data[tuple(
                    slice(constructor["t"], constructor["t"] + 1) if dim == "t" else slice(None)
                    for dim in ch.data.axes_order
                )].compute()
                arr = to_xyz(arr, ch.data.axes_order)
                arr = arr.astype(np.float32) / original_max
                self.make_vdb(vdbfname, arr)
                histogram_values = arr
            else:
                histogram_values = self.make_masked_vdb(vdbfname, ch, constructor, original_max)

            histogram = volume_histogram(histogram_values, hist_range)
            np.savez(
                histfname,
                data=histogram,
                data_max=np.array(original_max, dtype=np.float64),
                hist_min=np.array(hist_range[0], dtype=np.float64),
                hist_max=np.array(hist_range[1], dtype=np.float64),
                allow_pickle=False,
            )
            log(f"write vdb {vdbfname.name}")
        return []

    def get_data_range(self, ch):
        if np.issubdtype(ch.data.data.dtype, np.floating):
            low, high = dask.compute(ch.data.data.min(), ch.data.data.max())
            return float(low), float(high)

        info = np.iinfo(ch.data.data.dtype)
        return float(info.min), float(info.max)

    def make_vdb(self, vdbfname, arr):
        try:
            import openvdb as vdb
        except Exception:
            bpy.utils.expose_bundled_modules()
            import openvdb as vdb
        grid = vdb.FloatGrid()
        grid.name = "data"
        grid.copyFromArray(arr)
        vdb.write(str(vdbfname), grids=[grid])
        return

    def make_masked_vdb(self, vdbfname, ch, constructor, scale):
        try:
            import openvdb as vdb
        except Exception:
            bpy.utils.expose_bundled_modules()
            import openvdb as vdb

        grid = vdb.FloatGrid()
        grid.name = "data"
        acc = grid.getAccessor()
        histogram_values = []
        for xyz_start, data_region, mask_region in self.iter_masked_data_blocks(ch, constructor):
            data_block = data_region.compute()
            data_block = to_xyz(data_block, ch.data.axes_order)
            arr = data_block.astype(np.float32) / scale
            values = arr[mask_region]
            nonzero_values = values[values != 0]
            if len(nonzero_values) > 0:
                histogram_values.append(nonzero_values)

            xs, ys, zs = np.nonzero(mask_region)
            for dx, dy, dz in zip(xs, ys, zs):
                acc.setValueOn(
                    (int(xyz_start[0] + dx), int(xyz_start[1] + dy), int(xyz_start[2] + dz)),
                    float(arr[dx, dy, dz]),
                )
                # print(f"setting { (int(xyz_start[0] + dx), int(xyz_start[1] + dy), int(xyz_start[2] + dz))} to {float(arr[dx, dy, dz]),}")
        vdb.write(str(vdbfname), grids=[grid])
        if not histogram_values:
            return np.array([], dtype=np.float32)
        return np.concatenate(histogram_values)

    def iter_masked_data_blocks(self, ch, constructor):
        mask = ch.data.mask
        if hasattr(mask, "compute"):
            mask = mask.compute()
        mask = np.asarray(mask, dtype=bool)
        if not np.any(mask):
            return

        data = self.rechunk_masked_data(ch.data.data, ch.data.axes_order)
        data_shape = self.data_shape_xyz(ch)
        mask_shape = np.array(mask.shape, dtype=int)
        active_bounds = self.mask_data_bounds(mask, data_shape)
        spatial_slices = {
            dim: self.slices_overlapping_bounds(
                self.chunks_to_slices(data.chunks[ch.data.axes_order.index(dim)]),
                active_bounds[dim_ix],
            )
            for dim_ix, dim in enumerate("xyz")
            if dim in ch.data.axes_order
        }
        missing_spatial_slices = {
            dim: [slice(0, 1)]
            for dim in "xyz"
            if dim not in spatial_slices
        }
        spatial_slices = {**spatial_slices, **missing_spatial_slices}
        for region_slices in itertools.product(*(spatial_slices[dim] for dim in "xyz")):
            slices_by_dim = dict(zip("xyz", region_slices))
            xyz_start = np.array([
                slices_by_dim[dim].start if dim in slices_by_dim else 0
                for dim in "xyz"
            ], dtype=int)
            xyz_stop = np.array([
                slices_by_dim[dim].stop if dim in slices_by_dim else 1
                for dim in "xyz"
            ], dtype=int)
            mask_axis_indices = [
                np.minimum(
                    np.floor(np.arange(start, stop) * mask_length / data_length).astype(int),
                    mask_length - 1,
                )
                for start, stop, mask_length, data_length
                in zip(xyz_start, xyz_stop, mask_shape, data_shape)
            ]
            mask_region = mask[np.ix_(*mask_axis_indices)]
            if not np.any(mask_region):
                continue

            data_slices = tuple(
                slice(constructor["t"], constructor["t"] + 1)
                if dim == "t"
                else slices_by_dim[dim]
                for dim in ch.data.axes_order
            )
            yield xyz_start, data[data_slices], mask_region

    def rechunk_masked_data(self, data, axes_order):
        if not hasattr(data, "rechunk") or not hasattr(data, "chunks"):
            return data

        rechunk = {}
        for dim, target in zip("xyz", MIN_MASKED_CHUNK_SIZE_XYZ):
            if dim not in axes_order:
                continue
            axis = axes_order.index(dim)
            chunks = data.chunks[axis]
            if max(chunks) < target:
                rechunk[axis] = min(target, data.shape[axis])

        if not rechunk:
            return data

        return data.rechunk(rechunk)

    def mask_data_bounds(self, mask, data_shape):
        active = np.argwhere(mask)
        mask_start = active.min(axis=0)
        mask_stop = active.max(axis=0) + 1
        mask_shape = np.array(mask.shape, dtype=int)
        data_start = np.floor(mask_start * data_shape / mask_shape).astype(int)
        data_stop = np.ceil(mask_stop * data_shape / mask_shape).astype(int)
        data_start = np.clip(data_start, 0, data_shape)
        data_stop = np.clip(data_stop, data_start + 1, data_shape)
        return tuple(slice(int(start), int(stop)) for start, stop in zip(data_start, data_stop))

    def slices_overlapping_bounds(self, slices, bounds):
        overlapping = [
            region
            for region in slices
            if region.stop > bounds.start and region.start < bounds.stop
        ]
        return overlapping

    def data_shape_xyz(self, ch):
        return np.array([
            len_axis(dim, ch.data.axes_order, ch.data.data.shape)
            for dim in "xyz"
        ], dtype=int)

    def chunks_to_slices(self, chunks):
        starts = np.cumsum((0, *chunks[:-1]))
        return [slice(int(start), int(start + size)) for start, size in zip(starts, chunks)]

    def get_metadata(self, file_constructors, *, strict=False):
        hist = np.zeros(NR_HIST_BINS)
        data_max = 1.0
        hist_min = 0.0
        hist_max = 1.0
        for constructor in file_constructors:
            histfname = Path(str(constructor["template_str"]).format(**constructor)).with_suffix(".npz")
            try:
                with np.load(histfname, allow_pickle=False) as histfile:
                    hist += histfile["data"]
                    if "hist_min" in histfile:
                        hist_min = min(hist_min, float(histfile["hist_min"].item()))
                    if "hist_max" in histfile:
                        hist_max = max(hist_max, float(histfile["hist_max"].item()))
                    if "data_max" in histfile:
                        data_max = float(histfile["data_max"].item())
                    elif strict:
                        raise ValueError("Cache lacks a saved intensity scale")
                    else:
                        with np.load(histfname, allow_pickle=True) as legacy_histfile:
                            data_max = legacy_histfile["metadata"].item()["data_max"]
            except Exception as e:
                if strict:
                    raise
                print(e, " in reading histogram, skipping chunk")
                hist += np.zeros(NR_HIST_BINS)
        return volume_metadata(hist, hist_min, hist_max, data_max)
