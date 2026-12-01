import importlib.util
import copy
import os
from pathlib import Path
from urllib.parse import unquote_to_bytes, urljoin

import clearscale as cs
import numpy as np
import zarr

from ..data_model import ChannelDataModel, ChannelModel, ChannelVizModel, DatasetModel
from ..handle_blender_structs.progress_handling import log
from ..handle_blender_structs.units import unit_value

OME_ZARR_V_0_4_KWARGS = dict(dimension_separator="/", normalize_keys=False)
OME_ZARR_V_0_1_KWARGS = dict(dimension_separator=".")
MAX_LOGGED_ERROR_LENGTH = 160


class OmeZarrLoadError(ValueError):
    """The zarr group does not hold a valid OME-Zarr image that can be loaded."""


class ZarrLoader:
    """Create DatasetModels for OME-Zarr inputs.

    native_options() returns one DatasetModel for each native multiscale level.
    Each dataset contains one ChannelModel per channel. The ChannelDataModels
    store the dask array for that scale, channel index, source axes, affine pixel
    scale, unit, source path, and native resolution id used by the importer.
    """

    suffixes = ['.zarr']

    def native_options(self, input_file, axes_order=None, unit=None, scene_source=None, scene_system=None, **data_kwargs):
        metadata = self.metadata(input_file, scene_source=scene_source, scene_system=scene_system,
                                 axes_order_override=axes_order)
        axes_order = axes_order or metadata["axes_order"]
        unit = unit_value(unit if unit is not None else metadata["unit"])

        datasets = []
        for option in metadata["options"]:
            array = self.load_array(option)
            if (len(axes_order) != array.ndim or len(set(axes_order)) != len(axes_order)
                    or set(axes_order) - set('tczyx')):
                raise OmeZarrLoadError(
                    "Axis order must contain unique t/c/z/y/x entries, one per array dimension."
                )
            # Valid 0.6 coordinate systems are parsed as declared. The UI order
            # overrides how the stored array is interpreted, including slicing C.
            channel_count = array.shape[axes_order.find('c')] if 'c' in axes_order else 1
            data_axes_order = axes_order.replace('c', '')

            channels = []
            for ch_ix in range(channel_count):
                channels.append(ChannelModel(
                    cache_path="",
                    source_name=self._channel_name(metadata["ch_names"], ch_ix),
                    data=ChannelDataModel(
                        dataset_resolution=option["identifier"],
                        ix=ch_ix,
                        axes_order=data_axes_order,
                        source_axes_order=axes_order,
                        internal_path=option["path"],
                        affine=option["affine"],
                        unit=unit,
                        source=str(input_file),
                        **data_kwargs,
                    ),
                    viz=ChannelVizModel(ix=ch_ix),
                ))

            datasets.append(DatasetModel(
                name=f"{Path(str(input_file)).name}:{option['path']}",
                channels=channels,
            ))

        return datasets

    def metadata(self, input_file, **selection):
        try:
            file_globals, options = self.parse_zattrs(input_file, **selection)
        except OmeZarrLoadError as e:
            print(f"Could not load OME-Zarr: {e}")
            log(_shortened(str(e)))
            return {
                "axes_order": "",
                "unit": None,
                "ch_names": [],
                "options": [],
            }
        return {
            **file_globals,
            "options": options,
        }

    def load_array(self, option):
        if "array" in option:
            return option["array"]
        return self.open_zarr(option["store"])[option["path"]]

    def open_zarr(self, uri):
        uri = str(uri)
        if uri.startswith("file:"):
            uri = os.fsdecode(unquote_to_bytes(uri))
        uri = str(uri)
        store = _s3_store(uri) if uri.startswith("s3://") else uri
        try:
            return zarr.open_group(store, mode='r')
        except ModuleNotFoundError as e:
            if "fsspec" not in str(e):
                raise
            raise ModuleNotFoundError(f"Could not import fsspec dependency ({_fsspec_info()})") from e

    def scene_choices(self, uri):
        group = self.open_zarr(uri)
        parsed = cs.OmeZarrGroup.from_group(group)
        if not parsed.scenes:
            return [], []
        sources = list(parsed.scenes[0].unresolved_multiscale_paths)
        systems = [(f"scene:{s['name']}", s['name']) for s in group.attrs['ome']['scene'].get('coordinateSystems', [])]
        for path in sources:
            image = group[path].attrs['ome']['multiscales'][0]
            systems.extend((f"{path}#{s['name']}", f"{path}: {s['name']}") for s in image['coordinateSystems'])
        return sources, systems

    def parse_zattrs(self, uri, scene_source=None, scene_system=None, axes_order_override=None):
        group = self.open_zarr(uri)
        parsed = cs.OmeZarrGroup.from_group(group)
        registration = np.eye(4)
        target_unit = None
        prefix = ""
        if parsed.scenes:
            scene = parsed.scenes[0]
            images = {p: _loadable_multiscale(cs.OmeZarrGroup.from_group(group[p]))
                      for p in scene.unresolved_multiscale_paths}
            if not images:
                raise OmeZarrLoadError("This scene contains no image sources.")
            prefix = scene_source or next(iter(images))
            if prefix not in images:
                raise OmeZarrLoadError(f"Unknown scene source: {prefix}")
            scene = scene.with_resolved(images)
            if scene_system is None:
                _, systems = self.scene_choices(uri)
                scene_system = systems[0][0]
            if scene_system.startswith('scene:'):
                target = scene_system[len('scene:'):]
                frames = group.attrs['ome']['scene']['coordinateSystems']
                target_axes = next(s['axes'] for s in frames if s['name'] == target)
            else:
                target_path, name = scene_system.rsplit('#', 1)
                target = (images[target_path], name)
                frames = group[target_path].attrs['ome']['multiscales'][0]['coordinateSystems']
                target_axes = next(s['axes'] for s in frames if s['name'] == name)
            relation = scene.relation_from(images[prefix], to=target)
            if relation is None:
                raise OmeZarrLoadError("No supported transform from this source to the selected coordinate system.")
            registration = _scene_affine(relation, images[prefix].axes)
            units = {a.get('unit') for a in target_axes if a.get('type') == 'space'}
            if len(units) != 1:
                raise OmeZarrLoadError("Scene coordinate systems must use the same unit for all spatial axes.")
            target_unit = next(iter(units))
            group = group[prefix]

        zarrays = {}
        attrs, source_axes, permutation = _canonical_image_attrs(group.attrs, axes_order_override)

        def array_shape(path):
            """Callback to cache zarray handles while from_attrs uses them to obtain array shapes"""
            zarrays[path] = group[path]
            shape = zarrays[path].shape
            if permutation is not None:
                if len(shape) != len(permutation):
                    raise OmeZarrLoadError("Axis order must have one entry per array dimension.")
                return tuple(shape[i] for i in permutation)
            return shape

        multiscale = _loadable_multiscale(cs.OmeZarrGroup.from_attrs(attrs, shape_source=array_shape))

        file_globals = {
            "ch_names": _channel_labels(group.attrs),
            "axes_order": source_axes or "".join(str(axis) for axis in multiscale.axes),
            "unit": target_unit if prefix else _first_space_unit(multiscale),
        }

        space_axes = _space_axes(multiscale)
        options = []
        for path, scale in multiscale.items():
            if not prefix:
                scale = _in_unit_of_first_axis(scale, space_axes)
            pixel_size = scale.pixel_size
            default_size = pixel_size.get("x", 1.0)
            sizes = [pixel_size.get(axis, default_size) for axis in "xyz"]
            affine = np.diag([*sizes, 1.0])
            affine[:3, 3] = [scale.translation.get(axis, 0.0) for axis in "xyz"]
            affine = registration @ affine
            zarray = zarrays[path]
            option = {
                "identifier": len(options),
                "store": uri,
                "path": f"{prefix}/{path}" if prefix else path,
                "affine": affine.tolist(),
                "array": zarray,
                "shape": zarray.shape,
            }
            if np.issubdtype(zarray.dtype, np.floating):
                log("Floating point arrays cannot be loaded lazily, will use a lot of RAM")
            options.append(option)

        return file_globals, options

    def _channel_name(self, ch_names, ch_ix):
        if ch_ix < len(ch_names) and ch_names[ch_ix]:
            return ch_names[ch_ix]
        return None


def _channel_labels(attrs):
    # Labels are useful even when incomplete display settings make clearscale
    # discard OMERO metadata. Keep placeholders so channel indices stay aligned.
    ome = attrs.get('ome', attrs)
    omero = ome.get('omero')
    channels = omero.get('channels') if isinstance(omero, dict) else None
    if not isinstance(channels, list):
        return []
    return [channel.get('label', '') if isinstance(channel, dict)
            and isinstance(channel.get('label', ''), str) else '' for channel in channels]


def _canonical_image_attrs(attrs, axes_order_override):
    """Present legacy axis metadata in NGFF order to clearscale, without moving pixels.

    Some 0.4 writers store ZCYX. Canonicalize axes, transform vectors, and the
    shape callback together; retain the actual array order for channel slicing.
    """
    attrs = copy.deepcopy(dict(attrs))
    ome = attrs.get('ome', attrs)
    images = ome.get('multiscales', [])
    if not images or 'axes' not in images[0]:
        return attrs, None, None
    image = images[0]
    axes = image['axes']
    names = axes_order_override or ''.join(a['name'] for a in axes)
    if len(names) != len(axes) or len(set(names)) != len(names) or set(names) - set('tczyx'):
        raise OmeZarrLoadError("Found invalid or unsupported OME-Zarr: axis order must contain unique t/c/z/y/x entries, one per array dimension.")
    if axes_order_override:
        original_axes = {a['name']: a for a in axes}
        spatial_unit = next((a.get('unit') for a in axes if a.get('type') == 'space'), None)
        axes = [dict(name=a, type='time' if a == 't' else 'channel' if a == 'c' else 'space') for a in names]
        for axis in axes:
            if axis['type'] == 'space' and spatial_unit:
                axis['unit'] = spatial_unit
            elif axis['type'] == 'time' and original_axes.get('t', {}).get('unit'):
                axis['unit'] = original_axes['t']['unit']
    permutation = sorted(range(len(names)), key=lambda i: 'tczyx'.index(names[i]))
    image['axes'] = [axes[i] for i in permutation]

    def reorder(transform):
        for key in ('scale', 'translation'):
            if key in transform:
                transform[key] = [transform[key][i] for i in permutation]
        for child in transform.get('transformations', []):
            reorder(child)

    for container in [image, *image.get('datasets', [])]:
        for transform in container.get('coordinateTransformations', []):
            reorder(transform)
    return attrs, names, permutation


def _scene_affine(relation, axes):
    """Compose spatial affine relations while preserving source channel data."""
    if isinstance(relation, cs.SpatialRelationSequence):
        matrix = np.eye(4)
        for part in relation:
            matrix = _scene_affine(part, axes) @ matrix
            axes = part.target_axes(axes)
        return matrix
    if isinstance(relation, (cs.SameSpace, cs.PermutationTo, cs.ProjectionTo, cs.AxisRearrangementTo)):
        if set(axes) & set('xyz') != set(relation.target_axes(axes)) & set('xyz'):
            raise OmeZarrLoadError("Dropping or adding spatial axes is not supported.")
        # Affines use named XYZ coordinates; array order stays in source_axes_order.
        return np.eye(4)
    if isinstance(relation, cs.Translation):
        matrix = np.eye(4)
        matrix[:3, 3] = [relation.get(a, 0.0) for a in 'xyz']
        return matrix
    if isinstance(relation, cs.Affine):
        if any(relation.linear.at(a, b) != 0 for a in relation.axes for b in relation.axes
               if (a in 'xyz') != (b in 'xyz')):
            raise OmeZarrLoadError("Transforms mixing spatial and channel/time axes are unsupported.")
        return np.asarray(relation.with_axes('xyz').to_lists_homogeneous())
    raise OmeZarrLoadError(f"Unsupported scene transform: {type(relation).__name__}")


def _loadable_multiscale(ome_group) -> cs.Multiscale:
    """The first valid multiscale of the group, or an OmeZarrLoadError that says why there is none."""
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


def _shortened(message):
    if len(message) <= MAX_LOGGED_ERROR_LENGTH:
        return message
    return message[:MAX_LOGGED_ERROR_LENGTH].rstrip() + "…"


def append_uri(uri, append):
    if Path(uri).exists():
        return Path(uri) / append
    if uri[-1] != '/':
        uri += "/"
    return urljoin(uri, append)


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
