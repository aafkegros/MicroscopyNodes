from collections.abc import Sequence
from dataclasses import dataclass
from os import PathLike
from uuid import uuid4
from dask import array as da
from typing import Annotated, Tuple, List, Dict, Any, Generic, Literal, TypeVar
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator
import numpy as np
from cmap import Color, Colormap
from .handle_blender_structs.min_keys import min_keys
from .handle_blender_structs.units import output_scale_for_import_scale, unit_label_from_value, unit_value
from .io.artifacts import GeneratedImportsModel, write_mask

#######
#
# the data model is an intermediate shape that can easily be generated from code, back and forth the input GUI and into local cache files
# This can be handed to the blender_state managers to impact only the state of the tracked variables
# The rest of blender state is left to Blender itself to manage, as i do not want to mirror the entirety of Blender state
#
#######



# subtractive space as derived from https://trygvrad.github.io/multivariate-colormaps-for-n-dimensions/ (not a true implementation)
INIT_COLORS = [
    Color("#008AE4"),
    Color("#4A5B00"),
    Color("#A12352"),
    Color("#D55800"),
    Color("#9061D9"),
    Color("#006C4D"),
    Color("#CF458F"),
    Color("#0093AF"),
]

FORBIDDEN_CHANNEL_NAME_CHARACTERS = frozenset(
    '/*&|"^~!,{}()+$#@[];:?<>.-%\\='
)


def unique_channel_name(name: str, used) -> str:
    """Take the first free suffix. Blender bundle keys require underscores."""
    if name not in used:
        return name
    base, _, suffix = name.rpartition("_")
    if not (base and len(suffix) >= 3 and suffix.isascii() and suffix.isdigit()):
        base = name
    index = 1
    while (candidate := f"{base}_{index:03d}") in used:
        index += 1
    return candidate


def sanitize_channel_name(name: str) -> str:
    return "".join(
        "_" if character in FORBIDDEN_CHANNEL_NAME_CHARACTERS else character
        for character in name
    )


def channel_name_error(name: str) -> str | None:
    invalid = sorted(set(name) & FORBIDDEN_CHANNEL_NAME_CHARACTERS)
    if not invalid:
        return None
    characters = " ".join(repr(character) for character in invalid)
    return f"Channel names cannot contain: {characters}"


def validate_channel_name(name: str) -> str:
    error = channel_name_error(name)
    if error is not None:
        raise ValueError(error)
    return name


def _validate_axis_order(value, allowed, field_name):
    if not value:
        raise ValueError(f"{field_name} must not be empty")
    invalid = sorted(set(value) - set(allowed))
    if invalid:
        raise ValueError(f"{field_name} contains unsupported axes: {''.join(invalid)}")
    duplicates = sorted(axis for axis in set(value) if value.count(axis) > 1)
    if duplicates:
        raise ValueError(f"{field_name} contains duplicate axes: {''.join(duplicates)}")
    return value


CacheOption = Literal["IN_RAM", "TEMPORARY", "PATH", "WITH_PROJECT"]
Resolution = int | Literal["dynamic"]
FilePath = str | PathLike[str]
Image = np.ndarray | da.Array
PixelSize = float | tuple[float, float] | tuple[float, float, float]
Affine = Sequence[Sequence[float]] | np.ndarray
Palette = str | Colormap
Contrast = tuple[float, float] | list[tuple[float, float]]
_T = TypeVar("_T")


@dataclass(frozen=True)
class PerChannel(Generic[_T]):
    """Disambiguate per-channel contrast specifications from a single list of stops."""
    values: Sequence[_T]


def _array_axes(data: Image, axes_order: str | None, channel_axis: int | None = None) -> str:
    """Infer YX, ZYX or TCZYX, honoring an explicit channel position."""
    if not isinstance(data, (np.ndarray, da.Array)):
        raise TypeError("Expected a NumPy or Dask array")
    if any(not np.isfinite(n) or n <= 0 for n in data.shape):
        raise ValueError("Array dimensions must have known, positive lengths")
    if channel_axis is not None:
        if not isinstance(channel_axis, (int, np.integer)) or not -data.ndim <= channel_axis < data.ndim:
            raise ValueError("channel_axis must index an array dimension")
        channel_axis %= data.ndim
    if axes_order is None:
        if data.ndim == 5:
            axes = "tzyx"
            if channel_axis is None:
                channel_axis = 1
        else:
            axes = {2: "yx", 3: "zyx"}.get(data.ndim - int(channel_axis is not None))
        if axes is None:
            raise ValueError("Specify axes_order for layouts other than YX, ZYX or TCZYX")
        if channel_axis is not None:
            axes = axes[:channel_axis] + "c" + axes[channel_axis:]
        return axes
    axes = axes_order.lower()
    if len(axes) != data.ndim or not {"x", "y"} <= set(axes):
        raise ValueError("axes_order must match the array rank and include X and Y")
    if channel_axis is not None and axes[channel_axis] != "c":
        raise ValueError("channel_axis disagrees with axes_order")
    return axes


def apply_pixel_sizes(affine, sizes):
    """Override only specified XYZ spacings, preserving the reader's other coefficients."""
    for axis, size in enumerate(sizes):
        if size is not None:
            size = float(size)
            if not np.isfinite(size) or size <= 0:
                raise ValueError("Expected finite positive pixel sizes in XYZ order")
            affine[axis][axis] = size


class ChannelDataModel(BaseModel):
    """Lazy source data, frame range and XYZ affine in physical units."""
    dataset_resolution: int # currently static resolution identifier 

    ix: int # channel index in the original array used as unique identifier for the dataset TODO abstract this inot the ix in the dataset?
    axes_order: str # removes channel axis - optional later: make xarray?
    source_axes_order: str | None = None
    mask_path: str | None = None
    affine: List[List[float]] = Field(default_factory=lambda: np.eye(4).tolist()) #transforms into unit space
    unit: float #the data-unit in meters, affine transform maps into this
    frame_start: int | None = None
    frame_end: int | None = None

    source: str  # URI of the data
    internal_path: str | None = None # path inside container sources such as zarr
    min_rescale_xyz: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    _source_levels: tuple = PrivateAttr(default=())
    _source_chunk_bytes: int = PrivateAttr(default=0)
    _source_array_cache: Any = PrivateAttr(default=None)
    _data_cache: Any = PrivateAttr(default=None) # check if necessary?
    _mask_cache: Any = PrivateAttr(default=None)

    @staticmethod
    def affine_from_pixel_size(pixel_size: PixelSize, *, axes_order: str) -> list[list[float]]:
        """Build an XYZ transform from XY or XYZ spacing, or one size for all spatial axes."""
        axes = _validate_axis_order(axes_order.lower(), "tcxyz", "axes_order")
        if not {"x", "y"} <= set(axes):
            raise ValueError("axes_order must include X and Y")
        ndim = 3 if "z" in axes else 2
        sizes = np.asarray(pixel_size, dtype=float)
        if sizes.ndim == 0:
            sizes = np.full(ndim, sizes.item())
        if sizes.shape != (ndim,):
            raise ValueError(f"Expected {ndim} positive pixel sizes in XYZ order")
        result = np.eye(4).tolist()
        apply_pixel_sizes(result, sizes)
        return result

    def model_post_init(self, context):
        # Time-axis validation needs the array shape before the model is returned.
        if context and context.get("source_array") is not None:
            data = context["source_array"]
            self._source_array_cache = data
            self._source_chunk_bytes = int(np.prod(data.chunksize)) * data.dtype.itemsize

    @property
    def is_anonymous(self) -> bool:
        """Anonymous arrays can only be read in the Python session that owns them."""
        return self.source.startswith("array://")

    @property
    def mask(self):
        if self.mask_path is None:
            return None
        if self._mask_cache is None:
            self._mask_cache = np.load(self.mask_path, allow_pickle=False)
        return self._mask_cache

    @field_validator("min_rescale_xyz")
    def validate_min_rescale_xyz(cls, v):
        if any(value < 1 for value in v):
            raise ValueError("min_rescale_xyz values must be greater than or equal to 1.")
        return tuple(float(value) for value in v)

    @field_validator("axes_order")
    def validate_axes_order(cls, value):
        return _validate_axis_order(value, "txyz", "axes_order")

    @field_validator("source_axes_order")
    def validate_source_axes_order(cls, value):
        if value is None:
            return None
        return _validate_axis_order(value, "tcxyz", "source_axes_order")

    @property
    def data(self):
        channel_axis = self.channel_axis
        if channel_axis is None:
            return self._source_array
        if self._data_cache is None:
            import dask.array as da

            self._data_cache = da.take(
                self._source_array,
                indices=self.ix,
                axis=channel_axis,
            )
        return self._data_cache

    @property
    def _source_array(self):
        if self._source_array_cache is None:
            from .file_to_array.sources import open_source_array

            data = open_source_array(self.source, self.internal_path, axes_order=self.source_axes_order)
            self._source_chunk_bytes = int(np.prod(data.chunksize)) * data.dtype.itemsize
            data = self._stride_rescale(data)
            self._source_array_cache = data
        return self._source_array_cache

    def _stride_rescale(self, data, stride=None):
        slices = []
        axes_order = self.source_axes_order or self.axes_order
        for axis in axes_order:
            if axis in "xyz":
                step = int((stride or self.min_rescale_xyz)["xyz".find(axis)])
                slices.append(slice(None, None, max(step, 1)))
            else:
                slices.append(slice(None))
        return data[tuple(slices)]

    @property
    def channel_axis(self):
        if self.source_axes_order is None or "c" not in self.source_axes_order:
            return None
        return self.source_axes_order.find("c")

    @property
    def data_shape(self):
        shape = tuple(self._source_array.shape)
        channel_axis = self.channel_axis
        if channel_axis is None:
            return shape
        return tuple(
            dim
            for ix, dim in enumerate(shape)
            if ix != channel_axis
        )

    @property
    def data_dtype(self):
        return self._source_array.dtype

    @field_validator('affine')
    def validate_affine(cls, v):
        a = np.asarray(v, dtype=float)
        if a.shape != (4, 4):
            raise ValueError('Affine must be 4×4.')
        if not np.isfinite(a).all() or not np.array_equal(a[3], [0, 0, 0, 1]):
            raise ValueError("Affine must be finite with homogeneous last row [0, 0, 0, 1]")
        if np.linalg.slogdet(a[:3, :3])[0] == 0:
            raise ValueError("Affine must be invertible")
        return a.tolist()

    @field_validator("unit", mode="before")
    def parse_unit_scale(cls, v):
        scale = unit_value(v)
        if not np.isfinite(scale) or scale <= 0:
            raise ValueError("Unit must be a positive finite scale")
        return scale

    @model_validator(mode="after")
    def validate_frame_order(self):
        if self.source_axes_order is None:
            self.source_axes_order = self.axes_order
        if self.source_axes_order.replace("c", "") != self.axes_order:
            raise ValueError(
                "source_axes_order without its channel axis must match axes_order"
            )
        if "t" not in self.axes_order:
            self.frame_start = 0
            self.frame_end = 0
        if 't' in self.axes_order and self.frame_start is None:
            self.frame_start = 0
        if 't' in self.axes_order and self.frame_end is None:
            self.frame_end = self.data_shape[self.axes_order.find('t')]-1
        if 't' in self.axes_order:
            tdim = self.data_shape[self.axes_order.find('t')]
            if self.frame_start < 0 or self.frame_start >= tdim:
                raise ValueError(f"frame_start {self.frame_start} out of bounds for t axis length {tdim}")
            if self.frame_end < 0 or self.frame_end >= tdim:
                raise ValueError(f"frame_end {self.frame_end} out of bounds for t axis length {tdim}")
        if "t" in self.axes_order and self.frame_start > self.frame_end:
            raise ValueError("frame_start must not exceed frame_end")
        return self

    # should implement transforms for Zarr RFC-5, will then turn to floats
    @property
    def intrinsic_bbox(self) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
        sizes = dict(zip(self.axes_order, self.data_shape))
        # Index coordinates denote voxel centers. Transform the outer faces
        # so the first and last half voxels are included in the box.
        def bounds(axis):
            return -0.5, float(sizes.get(axis, 1)) - 0.5
        return bounds("x"), bounds("y"), bounds("z")

    @property
    def affine_matrix(self):
        return np.asarray(self.affine)

    def holder_affine(self, dataset_origin):
        # Apply the same offset to every channel before Blender converts
        # coordinates to single precision. Keep the source affine unchanged.
        affine = np.array(self.affine, dtype=float)
        affine[:3, 3] += dataset_origin
        return affine

    @property
    def transformed_bbox(self):
        xs, ys, zs = self.intrinsic_bbox
        corners = np.array([
            [x, y, z, 1]
            for x in xs for y in ys for z in zs
        ])
        tc = (self.affine_matrix @ corners.T).T[:, :3]
        mins = tc.min(0)
        maxs = tc.max(0)
        return (mins[0], maxs[0]), (mins[1], maxs[1]), (mins[2], maxs[2])


def contrast_stops(limits: Contrast) -> list[tuple[float, float]]:
    """Expand a range and check Blender ramp capacity and normalized coordinates."""
    stops = limits if isinstance(limits, list) else [(limits[0], 0.), (limits[1], 1.)]
    if (not 2 <= len(stops) <= 32 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in stops)
            or any(a[0] >= b[0] for a, b in zip(stops, stops[1:]))):
        raise ValueError("Use 2–32 increasing stops and values in [0, 1]")
    return stops


class ChannelVizModel(BaseModel):
    """Default representations and material settings for one channel."""
    ix: int = 0 
    name: str | None = None
    volume: bool = True
    surface: bool = False
    labelmask: bool = False
    emission: bool = True
    cmap: Colormap | None = None
    surf_resolution: int = 0 # will be deprecated?
    contrast_limits: Contrast | None = None
    opacity: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)

    @field_validator("contrast_limits")
    @classmethod
    def validate_contrast(cls, limits):
        if limits is not None:
            contrast_stops(limits)
        return limits

    @field_validator("name")
    @classmethod
    def valid_channel_name(cls, name):
        if name is None:
            return None
        return validate_channel_name(name)

    @model_validator(mode="before")
    @classmethod
    def set_ix_defaults(cls, data):
        if data is None:
            data = {}
        if not isinstance(data, dict):
            return data

        data = data.copy()
        ix = int(data.get("ix", 0) or 0)
        if data.get("name") is None:
            data["name"] = f"Channel {ix}"
        if data.get("cmap") is None:
            data["cmap"] = Colormap([INIT_COLORS[ix % len(INIT_COLORS)]])
        return data

class SourceModel(BaseModel):
    """A source channel, its visualization defaults and prepared imports."""

    @classmethod
    def from_file(cls, path: FilePath, *, channel: int = 0, name: str | None = None,
                  resolution: int | None = None, axes_order: str | None = None) -> "SourceModel":
        """Select a zero-based source channel for use in a dataset."""
        model = DatasetModel.from_file(path, resolution=resolution, axes_order=axes_order)
        if not 0 <= channel < len(model.channels):
            raise ValueError(f"No channel {channel} in {path}")
        result = model.channels[channel]
        if name is not None:
            result.viz.name = validate_channel_name(name)
        return result

    @classmethod
    def from_array(
        cls, data: Image, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, pixel_size: PixelSize | None = None,
        affine: Affine | None = None, unit: str | float = "µm",
    ) -> "SourceModel":
        """Select one lazy array channel. Pixel sizes are in native XYZ order."""
        model = DatasetModel.from_array(
            data, axes_order=axes_order, pixel_size=pixel_size, affine=affine, unit=unit,
        )
        if not 0 <= channel < len(model.channels):
            raise ValueError(f"No channel {channel} in array")
        result = model.channels[channel]
        if name is not None:
            result.viz.name = validate_channel_name(name)
        return result

    data: ChannelDataModel
    viz: ChannelVizModel
    source_name: str | None = None
    cache_path: str
    force_remaking_files: bool = False
    generated: GeneratedImportsModel = Field(default_factory=GeneratedImportsModel)

    # A second source can also have a channel zero. Keep its file index intact.
    dataset_ix: int | None = Field(default=None, ge=0)

    @property
    def slot(self):
        return self.data.ix if self.dataset_ix is None else self.dataset_ix

    @property
    def identifier(self):
        return f"ch_id{self.slot}"

    @property
    def name(self):
        return self.viz.name

    def import_for(self, min_type):
        return self.generated.for_type(min_type)

    def store_mask(self, mask):
        mask_path, mask = write_mask(self.cache_path, mask)
        self.data.mask_path = mask_path
        self.data._mask_cache = mask

    def apply_viz_defaults(self, defaults: List[ChannelVizModel]):
        ix = self.data.ix
        template = defaults[ix % len(defaults)] if defaults else self.viz
        if self.source_name and self.source_name.strip():
            name = sanitize_channel_name(self.source_name.strip())
        elif not defaults or ix < len(defaults):
            name = template.name or f"Channel {ix}"
        else:
            name = f"Channel {ix}"

        self.viz = template.model_copy(
            update={"ix": ix, "name": name},
        )

class DatasetModel(BaseModel):
    """Editable import configuration. Loading it creates the Blender objects."""

    @classmethod
    def from_file(
        cls, path: FilePath, *, resolution: Resolution | None = None,
        cache_option: CacheOption = "IN_RAM", cache_path: FilePath | None = None,
        axes_order: str | None = None,
    ) -> "DatasetModel":
        """Read metadata and lazy levels using the same defaults as the GUI.

        Resolution is a zero-based option index. RAM defaults to dynamic
        sampling. File caches default to the last available static option.
        """
        from .file_to_array.options import from_file
        from .ui.preferences import addon_preferences

        return from_file(path, addon_preferences(), resolution=resolution, cache_option=cache_option,
                         cache_path=cache_path, axes_order=axes_order)

    channels: Annotated[List[SourceModel], Field(min_length=1)]

    name: str | None = None
    cache_option: CacheOption = "IN_RAM"
    # User-selected root. SourceModel.cache_path includes the dataset hash.
    cache_path: str = ""
    dynamic_scale: bool = False
    slice_cube_mode: Literal["GEOMETRY", "SHADER"] = "SHADER"

    @classmethod
    def from_array(
        cls, data: Image, *, axes_order: str | None = None, name: str | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        unit: str | float = "µm", channel_names: Sequence[str] = (),
        source: FilePath | None = None, dataset_resolution: int = 0,
        internal_path: str | None = None,
    ) -> "DatasetModel":
        """Build lazy channels with XYZ pixel sizes or a homogeneous XYZ affine.

        Defaults are YX, ZYX and TCZYX for 2D, 3D and 5D arrays. File readers supply a
        reopenable source and may provide partial labels from their metadata.
        """
        axes = _array_axes(data, axes_order)
        if pixel_size is not None and affine is not None:
            raise ValueError("Supply either pixel_size or affine")
        if affine is None:
            transform = ChannelDataModel.affine_from_pixel_size(
                1.0 if pixel_size is None else pixel_size, axes_order=axes,
            )
        else:
            transform = np.asarray(affine, dtype=float).tolist()
        count = data.shape[axes.index("c")] if "c" in axes else 1
        if source is None and (isinstance(channel_names, str) or len(channel_names) not in (0, count)):
            raise ValueError(f"channel_names requires one name per channel ({count})")
        array = data if isinstance(data, da.Array) else da.from_array(data, chunks="auto")
        uri = str(source) if source is not None else f"array://{uuid4().hex}"
        channels = []
        for ix in range(count):
            channel_data = ChannelDataModel.model_validate({
                "ix": ix, "source": uri, "source_axes_order": axes,
                "axes_order": axes.replace("c", ""), "affine": transform, "unit": unit,
                "dataset_resolution": dataset_resolution, "internal_path": internal_path,
            }, context={"source_array": array})
            label = channel_names[ix] if ix < len(channel_names) else None
            channels.append(SourceModel(
                data=channel_data, viz=ChannelVizModel(ix=ix),
                source_name=label or None, cache_path="",
            ))
        model = cls(name=name, channels=channels)
        if source is None:
            model.apply_viz_defaults([])
        return model

    @classmethod
    def from_image(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        colormap: Palette | Sequence[Palette] | None = None,
        contrast_limits: Contrast | PerChannel[Contrast] | None = None,
        opacity: float | Sequence[float] | None = None,
    ) -> "DatasetModel":
        """Map scale and translation in array order, skipping time and channel axes."""
        from .api.adapters import apply_image_settings, spatial_affine

        axes = _array_axes(data, axes_order, channel_axis)
        model = cls.from_array(
            data, name=name, axes_order=axes, channel_names=channel_names, unit=unit,
            affine=spatial_affine(axes, scale, translate),
        )
        apply_image_settings(model, colormap, contrast_limits, opacity)
        return model

    @classmethod
    def from_labels(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        colormap: Palette | Sequence[Palette] | None = None,
        cache_option: CacheOption = "TEMPORARY", cache_path: FilePath | None = None,
    ) -> "DatasetModel":
        """Build integer labelmask meshes using temporary files by default."""
        if cache_option == "IN_RAM":
            raise ValueError("Label masks require file storage, not IN_RAM")
        if not isinstance(data, (np.ndarray, da.Array)) or data.dtype.kind not in "iub":
            raise TypeError("Labels must be an integer or boolean NumPy or Dask array")
        model = cls.from_image(
            data, name=name, channel_axis=channel_axis, axes_order=axes_order,
            channel_names=channel_names, scale=scale, translate=translate, unit=unit, colormap=colormap,
        )
        model.cache_option = cache_option
        model.cache_path = str(cache_path or "")
        for ch in model.channels:
            ch.viz.volume = False
            ch.viz.surface = False
            ch.viz.labelmask = True
        return model

    def apply_viz_defaults(self, defaults: List[ChannelVizModel]):
        # Blender's name callback only runs in the UI. Keep source_name
        # intact and disambiguate labels that sanitize to the same bundle key.
        used = set()
        for channel in self.channels:
            channel.apply_viz_defaults(defaults)
            channel.viz.name = unique_channel_name(channel.name, used)
            used.add(channel.name)

    @property
    def local_files_exist(self):
        for channel in self.channels:
            for min_type in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK):
                if getattr(channel.viz, min_type.name.lower(), False):
                    if not channel.import_for(min_type).file_backed:
                        return False
        return True

    @property
    def unit_label(self):
        return unit_label_from_value(self.channels[0].data.unit) or "unit"

    @field_validator("channels")
    def deduplicate_channel_names(cls, channels):
        used = set()
        for i, ch in enumerate(channels):
            name = unique_channel_name(ch.name, used)
            if name != ch.name:
                # The same SourceModel may be supplied more than once.
                channels[i] = ch.model_copy(update={"viz": ch.viz.model_copy(update={"name": name})})
            used.add(name)
        return channels

    # TODO this doesnt have to be here and could be parsed in gn    
    @field_validator("channels")
    def no_different_units(cls, channels):
        units = [ch.data.unit for ch in channels]
        if len(set(units)) != 1:
            raise ValueError("All channel units need to currently be the same")
        return channels

    @property
    def intermediate_bbox(self):
        # this is pre-loc and output transform, in channel units
        bbs = [ch.data.transformed_bbox for ch in self.channels]
        mins = [min(b[i][0] for b in bbs) for i in range(3)]
        maxs = [max(b[i][1] for b in bbs) for i in range(3)]
        mins = np.array(mins, dtype=float)
        maxs = np.array(maxs, dtype=float)
        return mins, maxs, maxs - mins
        
    @property
    def dataset_origin_world(self):
        mins, _, _ = self.intermediate_bbox
        return -mins

    @property
    def dataset_center_world(self):
        _, _, extent = self.intermediate_bbox
        return extent / 2.0

    @model_validator(mode="after")
    def set_defaults(self):
        if not self.name:
            self.name = 'Microscopy Dataset'
        return self

class SceneModel(BaseModel):
    output_scale: float # conversion factor for blender scales
    import_transform: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    def import_placement(self, input_scale, bbox):
        """Scale and origin offset before any user edits to the holder."""
        scale = float(input_scale) / self.output_scale
        # Origin preserves source coordinates. Center modes anchor the bounds.
        mins, _, extent = bbox
        offset = -np.asarray(self.import_transform) * extent if any(self.import_transform) else mins
        return scale, offset * scale

    @field_validator("output_scale", mode="before")
    def parse_output_scale(cls, v):
        return cls.output_scale_value(v)

    @field_validator("import_transform", mode="before")
    def parse_import_transform(cls, value):
        if isinstance(value, str):
            return {
                "ZERO": (0.0, 0.0, 0.0),
                "XY_CENTER": (0.5, 0.5, 0.0),
                "XYZ_CENTER": (0.5, 0.5, 0.5),
            }[value]
        return tuple(float(component) for component in value)

    @classmethod
    def output_scale_value(cls, value):
        return output_scale_for_import_scale(value)
