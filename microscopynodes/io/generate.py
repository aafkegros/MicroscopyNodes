from pathlib import Path
import tempfile

from ..handle_blender_structs.min_keys import min_keys
from ..handle_blender_structs.progress_handling import source_progress
from .factories import DataIOFactory


def hash_path(path):
    import hashlib
    h = hashlib.sha1(path.encode()).digest()
    return str(int.from_bytes(h[:4], "big") % 10**8)


def channel_cache_path(storage, root, source):
    if storage == "IN_RAM":
        return ""
    if storage == "TEMPORARY":
        path = tempfile.gettempdir()
    else:
        import bpy
        path = bpy.path.abspath(root if storage == "PATH" else "//")
        if not path:
            raise ValueError("Choose a cache directory or save the .blend file before using project storage.")
    return str(Path(path) / hash_path(source))


def prepare_channel_files(channel, *, cached_only=False):
    """Populate one channel's enabled imports. Return None on a cache miss."""
    for output_type in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
        if not getattr(channel.viz, output_type.name.lower(), False):
            continue
        data_io = DataIOFactory(output_type)
        generated = channel.import_for(output_type)
        if cached_only:
            if channel.force_remaking_files:
                return None
            constructors = data_io.generate_file_constructors(channel)
            if not constructors or not all(map(data_io.cached, constructors)):
                return None
            try:
                metadata = data_io.get_metadata(constructors, strict=True)
            except Exception:
                # A broken sidecar must be rebuilt by the export worker.
                channel.force_remaking_files = True
                return None
        else:
            constructors = data_io.make_local_files(channel)
            metadata = data_io.get_metadata(constructors)
        generated.constructors = constructors
        generated.metadata = metadata
    return channel


def generate_local_files(dataset_model, *, cached_only=False):
    messages = dict.fromkeys((ch.data.source for ch in dataset_model.channels), "")
    for channel in dataset_model.channels:
        with source_progress(messages, channel.data.source):
            if prepare_channel_files(channel, cached_only=cached_only) is None:
                return None
    return dataset_model
