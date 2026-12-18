from ..handle_blender_structs.min_keys import min_keys
from .factories import DataIOFactory


def generate_local_files(dataset_model, *, cached_only=False):
    for channel in dataset_model.channels:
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
    return dataset_model
