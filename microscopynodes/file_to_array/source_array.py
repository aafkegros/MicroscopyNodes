import importlib.util
import os
import ssl
import sys
from functools import cache
from pathlib import Path
from urllib.parse import unquote_to_bytes

import dask.array as da
import tifffile
import zarr


def open_source_array(source, internal_path=None):
    source = str(source)
    suffix = Path(source).suffix.lower()
    if suffix in {".tif", ".tiff"}:
        return da.from_zarr(tifffile.imread(source, aszarr=True))
    if suffix == ".zarr" or ".zarr" in source:
        group = open_zarr_group(source)
        array = group[internal_path] if internal_path else group
        return da.from_zarr(array)
    raise ValueError(f"Could not infer array loader from source path: {source}")


def open_zarr_group(uri):
    uri = str(uri)
    if uri.startswith("file:"):
        uri = os.fsdecode(unquote_to_bytes(uri))
    store = _s3_store(uri) if uri.startswith("s3://") else uri
    try:
        return zarr.open_group(store, mode="r", **zarr_options(uri))
    except ModuleNotFoundError as e:
        if "fsspec" not in str(e):
            raise
        raise ModuleNotFoundError(f"Could not import fsspec dependency ({_fsspec_info()})") from e


def _s3_store(uri):
    try:
        import s3fs
    except ModuleNotFoundError as e:
        raise ModuleNotFoundError(f"s3 zarr requires s3fs ({_fsspec_info()})") from e
    return s3fs.S3Map(root=uri, s3=s3fs.S3FileSystem(anon=True), check=False)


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
