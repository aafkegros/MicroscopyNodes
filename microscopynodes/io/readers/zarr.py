from __future__ import annotations

import asyncio
import importlib.util
import os
import ssl
import sys
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Callable
from urllib.parse import unquote_to_bytes

import dask.array as da
import numpy as np
import zarr
from zarr.core.sync import sync

from .chunks import read_chunks
from .remote import RemoteStore

if TYPE_CHECKING:
    import clearscale as cs

OME_ZARR_V_0_4_KWARGS = dict(dimension_separator="/", normalize_keys=False)
OME_ZARR_V_0_1_KWARGS = dict(dimension_separator=".")

# The standalone RAM worker receives requests already checked by its host.
online_access: Callable[[], bool] | None = None
OFFLINE_ERROR = "Blender is offline. Enable Allow Online Access to read remote microscopy data."


def check_source_access(source):
    """Check remote stores before opening them or dispatching a lazy read."""
    scheme, separator, _ = str(source).partition("://")
    if not separator or scheme.lower() in {"file", "array"} or len(scheme) == 1:
        return
    if online_access is not None and not online_access():
        raise RuntimeError(OFFLINE_ERROR)


class OmeZarrLoadError(ValueError):
    """The zarr group does not hold a valid OME-Zarr image that can be loaded."""


def remote_zarr(path):
    return str(path).startswith(("https://", "http://", "s3://")) and ".zarr" in str(path)


async def _open_levels(group, paths):
    # Zarr's own loop overlaps metadata requests. The caller waits for all levels.
    arrays = await asyncio.gather(*(
        zarr.api.asynchronous.open_array(store=group.store, path=path, mode="r",
                                         zarr_format=group.metadata.zarr_format)
        for path in paths
    ))
    return {path: zarr.Array(array) for path, array in zip(paths, arrays)}


def _dask_array(array, axes):
    # Zarr exposes inner chunks separately from the optional v3 shard.
    # Bound fan-out for unsharded stores where each chunk is a separate key.
    shards = array.shards
    chunks = read_chunks(array.shape, array.chunks, array.dtype.itemsize, axes,
                         shards=shards, max_chunks=None if shards else 64,
                         remote=isinstance(array.store, RemoteStore))
    return da.from_zarr(array, chunks=chunks)


class ZarrLoader:
    suffixes = (".zarr",)

    def open_array(self, source, internal_path=None, *, axes_order=None):
        group = self.open_zarr(source)
        array = group[internal_path] if internal_path else group
        return _dask_array(array, axes_order or getattr(array.metadata, "dimension_names", None) or ())

    def native_options(self, input_file, axes_order=None, unit=None, metadata=None):
        from ..arrays import SourceLevel

        metadata = metadata or self.metadata(input_file)
        levels = []
        for option in metadata["options"]:
            array = option["array"]
            level = SourceLevel.from_array(
                _dask_array(array, axes_order or metadata["axes_order"]),
                name=f"{Path(str(input_file)).name}:{option['path']}",
                source=input_file,
                axes_order=axes_order or metadata["axes_order"],
                affine=option["affine"],
                unit=unit if unit is not None else metadata["unit"],
                channel_names=metadata["ch_names"],
                dataset_resolution=option["identifier"],
                internal_path=option["path"],
            )
            # One logical Dask read may fetch many individual storage keys.
            if array.shards is None:
                for source in level.sources:
                    source._storage_chunks = array.chunks
            levels.append(level)
        return levels

    def metadata(self, input_file):
        file_globals, options = self.parse_zattrs(input_file)
        return {
            **file_globals,
            "options": options,
        }

    def open_zarr(self, uri):
        uri = str(uri)
        check_source_access(uri)
        if uri.startswith("file:"):
            uri = os.fsdecode(unquote_to_bytes(uri))
        try:
            if uri.startswith("s3://"):
                store = _s3_store(uri)
            elif uri.startswith(("http://", "https://")):
                store = RemoteStore.from_url(uri, read_only=True, **zarr_options(uri))
            else:
                store = uri
            return zarr.open_group(store, mode="r")
        except ModuleNotFoundError as e:
            if "fsspec" not in str(e):
                raise
            raise ModuleNotFoundError(f"Could not import fsspec dependency ({_fsspec_info()})") from e

    def parse_zattrs(self, uri):
        import clearscale as cs

        group = self.open_zarr(uri)

        zarrays = {}

        def array_shape(path):
            # Fetch just the pyramid that clearscale is requesting.
            if path not in zarrays and remote_zarr(uri):
                attrs = group.attrs.get("ome", group.attrs)
                for scale in attrs.get("multiscales", []):
                    paths = [d["path"] for d in scale["datasets"]]
                    if path in paths:
                        zarrays.update(sync(_open_levels(group, paths)))
                        break
            if path not in zarrays:
                zarrays[path] = zarr.open_array(store=group.store, path=path, mode="r")
            return zarrays[path].shape

        multiscale = _loadable_multiscale(cs.OmeZarrGroup.from_attrs(group.attrs, shape_source=array_shape))

        omero = multiscale.ome.omero
        file_globals = {
            "ch_names": [channel.label or "" for channel in (omero.channels if omero else ())],
            "axes_order": "".join(str(axis) for axis in multiscale.axes),
            "unit": _first_space_unit(multiscale),
        }

        space_axes = _space_axes(multiscale)
        options = []
        for path, scale in multiscale.items():
            scale = _in_unit_of_first_axis(scale, space_axes)
            pixel_size = scale.pixel_size
            default_size = pixel_size.get("x", 1.0)
            sizes = [pixel_size.get(axis, default_size) for axis in "xyz"]
            affine = np.diag([*sizes, 1.0])
            affine[:3, 3] = [scale.translation.get(axis, 0.0) for axis in "xyz"]
            options.append({
                "identifier": len(options),
                "path": path,
                "affine": affine.tolist(),
                "array": zarrays[path],
            })

        return file_globals, options


def _loadable_multiscale(ome_group) -> cs.Multiscale:
    """The first valid multiscale of the group, or an OmeZarrLoadError that says why there is none."""
    import clearscale as cs

    if ome_group.multiscales:
        return ome_group.multiscales[0]
    if ome_group.kind is None:
        raise OmeZarrLoadError("No OME-Zarr image found at this path.")
    if ome_group.kind is cs.GroupKind.INVALID:
        raise OmeZarrLoadError(f"Found invalid or unsupported OME-Zarr: {ome_group.invalid_objects[0].error}")
    hint = f" (e.g. '{ome_group.children[0].path}')" if ome_group.children else ""
    raise OmeZarrLoadError(
        f"This {ome_group.kind.value} group holds no image itself, try a path of an image inside it{hint}."
    )


def _space_axes(multiscale: cs.Multiscale):
    return [axis for axis, ome_axis in multiscale.ome_zarr_axes.items() if ome_axis.type == "space"]


def _first_space_unit(multiscale):
    for axis in _space_axes(multiscale):
        return multiscale.unit[axis] or None
    return None


def _in_unit_of_first_axis(scale: cs.Scale, space_axes):
    """Pixel sizes of the space axes expressed in the unit of the first one, so that their sizes can be compared.
    A Scale whose units can not be converted (e.g. unspecified or unrecognized) is kept as it is."""
    if not space_axes or len({scale.unit[axis] for axis in space_axes}) == 1:
        return scale
    try:
        return scale.with_unit_converted({axis: scale.unit[space_axes[0]] for axis in space_axes})
    except ValueError:
        return scale


def _s3_store(uri):
    try:
        import s3fs
    except ModuleNotFoundError as e:
        raise ModuleNotFoundError(f"s3 zarr requires s3fs ({_fsspec_info()})") from e
    return RemoteStore.from_url(uri, storage_options={"anon": True}, read_only=True)


def _fsspec_info():
    try:
        import fsspec
    except ModuleNotFoundError:
        return "missing"

    chained = importlib.util.find_spec("fsspec.implementations.chained") is not None
    return (
        f"{getattr(fsspec, '__version__', 'unknown')} "
        f"at {getattr(fsspec, '__file__', 'unknown')}, chained={chained}"
    )


@cache
def _macos_ssl_context():
    # A stable context lets fsspec reuse its HTTPS connection pool.
    return ssl.create_default_context(cafile="/etc/ssl/cert.pem")


def zarr_options(uri):
    """Use the macOS trust store when Blender ships without root certificates."""
    if (sys.platform == "darwin" and str(uri).startswith("https://")
            and Path("/etc/ssl/cert.pem").is_file()):
        return {"storage_options": {"ssl": _macos_ssl_context()}}
    return {}
