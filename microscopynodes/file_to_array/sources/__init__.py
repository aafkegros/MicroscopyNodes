"""Source readers shared by Blender and the standalone preview worker."""
from .hdf5 import Hdf5Loader
from .mrc import MrcLoader
from .nd2 import Nd2Loader
from .tif import TifLoader
from .zarr import ZarrLoader


def get_loader(path):
    # OME-Zarr URLs may point to a group inside the store.
    for part in reversed(str(path).lower().split("?", 1)[0].split("/")):
        for loader in (TifLoader, ZarrLoader, MrcLoader, Hdf5Loader, Nd2Loader):
            if part.endswith(loader.suffixes):
                return loader()
    return None


def open_source_array(source, internal_path=None, *, axes_order=None):
    loader = get_loader(source)
    if loader is None:
        raise ValueError(f"Could not infer array loader from source path: {source}")
    if isinstance(loader, ZarrLoader):
        return loader.open_array(source, internal_path, axes_order=axes_order)
    return loader.open_array(source, internal_path)
