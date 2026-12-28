from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from os import PathLike
from uuid import uuid4
from dask import array as da
from typing import TYPE_CHECKING, Annotated, Tuple, List, Any, Generic, Literal, TypeVar
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator
import numpy as np
import cmap
from cmap import Color, Colormap
from .handle_blender_structs.units import output_scale_for_import_scale, unit_label_from_value, unit_value
from .io.artifacts import ChannelImportModel, Products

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

def default_colormap(ix: int) -> Colormap:
    """Choose a native color by channel position, independent of file and shader slots."""
    return Colormap([INIT_COLORS[ix % len(INIT_COLORS)]])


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


FileCacheOption = Literal["TEMPORARY", "PATH", "WITH_PROJECT"]
CacheOption = Literal["IN_RAM", FileCacheOption]
Resolution = int | Literal["dynamic"]
FilePath = str | PathLike[str]
Image = np.ndarray | da.Array
PixelSize = float | tuple[float, float] | tuple[float, float, float]
Affine = Sequence[Sequence[float]] | np.ndarray
# Keep cmap's type-only forward references lazy for runtime get_type_hints().
type ColormapLike = cmap.ColormapLike
Contrast = tuple[float, float] | list[tuple[float, float]]


def apply_pixel_sizes(affine, sizes):
    """Override only specified XYZ spacings, preserving the reader's other coefficients."""
    for axis, size in enumerate(sizes):
        if size is not None:
            size = float(size)
            if not np.isfinite(size) or size <= 0:
                raise ValueError("Expected finite positive pixel sizes in XYZ order")
            affine[axis][axis] = size


class SourceModel(BaseModel):
    """Lazy source data, frame range and XYZ affine in physical units."""
    name: str = Field(default="", description="Name used when adding this source.")
    source_name: str | None = Field(default=None, description="Original channel label from the reader.")
    dataset_resolution: int = Field(description="Zero-based resolution index in the source dataset.")

    @classmethod
    def from_file(cls, path: FilePath, *, channel: int = 0, name: str | None = None,
                  resolution: int | None = None, axes_order: str | None = None) -> "SourceModel":
        """Select one channel and resolution from file metadata without loading a scene."""
        from .file_to_array.options import read_source_options, select_source
        from .ui.preferences import addon_preferences

        options = read_source_options(str(path), addon_preferences(), axes_order=axes_order)
        index = 0 if resolution is None else resolution
        if type(index) is not int or not 0 <= index < len(options):
            raise ValueError(f"Invalid resolution {index} for {path}")
        if not 0 <= channel < len(options[index].sources):
            raise ValueError(f"No channel {channel} in {path}")
        source = select_source(options, index, channel, cache_option="IN_RAM")
        if name is not None:
            source.name = validate_channel_name(name)
        return source

    @classmethod
    def from_array(
        cls, data: Image, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, pixel_size: PixelSize | None = None,
        affine: Affine | None = None, unit: str | float = "µm",
    ) -> "SourceModel":
        """Select one array channel with XYZ calibration, keeping the data lazy."""
        from .file_to_array.arrays import array_sources

        sources = array_sources(data, axes_order=axes_order, pixel_size=pixel_size, affine=affine, unit=unit)
        if not 0 <= channel < len(sources):
            raise ValueError(f"No channel {channel} in array")
        source = sources[channel]
        if name is not None:
            source.name = validate_channel_name(name)
        return source

    ix: int = Field(description="Zero-based channel index in the original array.")
    axes_order: str = Field(description="Array axes after selecting the channel, for example zyx.")
    source_axes_order: str | None = Field(default=None, description="Original axis order including c for multichannel data.")
    mask_path: str | None = Field(default=None, description="Optional NumPy mask file.")
    affine: List[List[float]] = Field(description="4×4 transform from XYZ voxel coordinates to physical coordinates.", default_factory=lambda: np.eye(4).tolist())
    unit: float = Field(description="Length of one physical unit in meters. Also accepts a unit label such as µm.")
    frame_start: int | None = Field(default=None, description="First source frame, zero-based and inclusive.")
    frame_end: int | None = Field(default=None, description="Last source frame, zero-based and inclusive.")

    source: str = Field(description="File path or URI identifying the array.")
    internal_path: str | None = Field(default=None, description="Array path inside a container such as Zarr.")
    min_rescale_xyz: Tuple[float, float, float] = Field(default=(1.0, 1.0, 1.0), description="Minimum rescaling factors in XYZ order.")
    # Lightweight reader choices survive selection without reopening all pyramid levels.
    _source_choices: tuple = PrivateAttr(default=())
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
        """Resolve the channel name and retain a supplied lazy array for subsequent reads."""
        if not self.name:
            self.name = sanitize_channel_name((self.source_name or "").strip()) or f"Channel {self.ix}"
        validate_channel_name(self.name)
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
    def mask(self) -> np.ndarray | None:
        """Mask loaded on first access from `mask_path`, or `None` when no path is configured."""
        if self.mask_path is None:
            return None
        if self._mask_cache is None:
            self._mask_cache = np.load(self.mask_path, allow_pickle=False)
        return self._mask_cache

    @field_validator("min_rescale_xyz")
    def _validate_min_rescale_xyz(cls, v):
        if any(value < 1 for value in v):
            raise ValueError("min_rescale_xyz values must be greater than or equal to 1.")
        return tuple(float(value) for value in v)

    @field_validator("axes_order")
    def _validate_axes_order(cls, value):
        return _validate_axis_order(value, "txyz", "axes_order")

    @field_validator("source_axes_order")
    def _validate_source_axes_order(cls, value):
        if value is None:
            return None
        return _validate_axis_order(value, "tcxyz", "source_axes_order")

    @property
    def data(self) -> da.Array:
        """Lazy array with the channel axis removed."""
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
    def channel_axis(self) -> int | None:
        """Zero-based position of C in the source array, or `None` for an array without a channel axis."""
        if self.source_axes_order is None or "c" not in self.source_axes_order:
            return None
        return self.source_axes_order.find("c")

    @property
    def data_shape(self) -> tuple[int, ...]:
        """Shape of the selected channel in array order, with the channel axis removed."""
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
    def data_dtype(self) -> np.dtype:
        """NumPy data type of the source array before visualization processing."""
        return self._source_array.dtype

    @field_validator('affine')
    @classmethod
    def _validate_affine(cls, v: Affine) -> list[list[float]]:
        a = np.asarray(v, dtype=float)
        if a.shape != (4, 4):
            raise ValueError('Affine must be 4×4.')
        if not np.isfinite(a).all() or not np.array_equal(a[3], [0, 0, 0, 1]):
            raise ValueError("Affine must be finite with homogeneous last row [0, 0, 0, 1]")
        if np.linalg.slogdet(a[:3, :3])[0] == 0:
            raise ValueError("Affine must be invertible")
        return a.tolist()

    @field_validator("unit", mode="before")
    def _parse_unit_scale(cls, v):
        scale = unit_value(v)
        if not np.isfinite(scale) or scale <= 0:
            raise ValueError("Unit must be a positive finite scale")
        return scale

    @model_validator(mode="after")
    def _validate_frame_order(self):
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
        """XYZ bounds in voxel coordinates, including the outer half voxel on each side."""
        sizes = dict(zip(self.axes_order, self.data_shape))
        # Index coordinates denote voxel centers. Transform the outer faces
        # so the first and last half voxels are included in the box.
        def bounds(axis):
            return -0.5, float(sizes.get(axis, 1)) - 0.5
        return bounds("x"), bounds("y"), bounds("z")

    @property
    def affine_matrix(self) -> np.ndarray:
        """4×4 NumPy matrix mapping XYZ voxel centers into physical dataset coordinates."""
        return np.asarray(self.affine)

    def holder_affine(self, dataset_origin: np.ndarray) -> np.ndarray:
        """Return a copy of the source affine translated by `dataset_origin` in physical XYZ units."""
        # Apply the same offset to every channel before Blender converts
        # coordinates to single precision. Keep the source affine unchanged.
        affine = np.array(self.affine, dtype=float)
        affine[:3, 3] += dataset_origin
        return affine

    @property
    def transformed_bbox(self) -> tuple[tuple[float, float], ...]:
        """Axis-aligned XYZ bounds in physical dataset units after applying the affine."""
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


AlphaMode = Literal["Linear Alpha", "Constant Alpha"]


@dataclass
class VolumeShader:
    """Settings to apply to a volume branch. None leaves a control unchanged."""

    colormap: ColormapLike | Colormap | None = None
    contrast_limits: Contrast | None = None
    alpha_limits: tuple[float, float] | None = None
    opacity: float | None = None
    emission: bool | None = None
    alpha_mode: AlphaMode | None = None


@dataclass
class MeshShader:
    """Settings for a surface or label mask branch."""

    attribute: str | None = None
    colormap: ColormapLike | Colormap | None = None
    emission: bool | None = None


class ChannelVizModel(BaseModel):
    """Default representations and material settings for one channel."""
    ix: int = Field(default=0, description="Channel position used to choose the default name and color.")
    name: str = Field(description="Name of the channel in the Blender bundle.", default_factory=lambda data: f"Channel {data['ix']}")
    volume: bool = Field(default=True, description="Create a volume channel.")
    surface: bool = Field(default=False, description="Extract a surface from the scalar grid.")
    iso_threshold: float | None = Field(
        default=None, ge=0., le=1.001, allow_inf_nan=False,
        description="Surface isovalue in normalized grid units. None uses the automatic value on creation "
                    "and preserves the Blender modifier value on updates.",
    )
    labelmask: bool = Field(default=False, description="Import integer labels as meshes.")
    emission: bool = Field(default=True, description="Enable emission on the default shader.")
    cmap: Colormap = Field(description="Color palette for this channel. Defaults to a color based on its position.", default_factory=lambda data: default_colormap(data["ix"]))
    surf_resolution: int = Field(default=0, description="Resolution setting for mesh generation.")
    contrast_limits: Contrast | None = Field(default=None, description="Lower and upper limits or a sequence of (stop, value) pairs.")
    opacity: float | None = Field(description="Opacity setting from 0 to 100.", default=None, ge=0, le=100, allow_inf_nan=False)

    @property
    def volume_shader(self) -> VolumeShader:
        """Return a fresh volume style without representation or source settings."""
        limits = self.contrast_limits
        return VolumeShader(colormap=self.cmap, emission=self.emission, opacity=self.opacity,
                            contrast_limits=list(limits) if isinstance(limits, list) else limits)

    @property
    def mesh_shader(self) -> MeshShader:
        """Return a fresh surface or label mask style, leaving the attribute unset."""
        return MeshShader(colormap=self.cmap, emission=self.emission)

    @field_validator("contrast_limits")
    @classmethod
    def _validate_contrast(cls, limits):
        if limits is not None:
            contrast_stops(limits)
        return limits

    @field_validator("name")
    @classmethod
    def _valid_channel_name(cls, name):
        if name is None:
            return None
        return validate_channel_name(name)

    @model_validator(mode="before")
    @classmethod
    def _set_ix_defaults(cls, data):
        if data is None:
            data = {}
        if not isinstance(data, dict):
            return data

        data = data.copy()
        for key in ("name", "cmap"):
            if data.get(key) is None:
                data.pop(key, None)
        return data

    def _for_channel(self, ix: int, name: str) -> "ChannelVizModel":
        """Resolve omitted names and palettes when the output index is known."""
        settings = {key: getattr(self, key) for key in self.model_fields_set}
        settings.setdefault("name", name)
        settings["ix"] = ix
        return ChannelVizModel(**settings)


class ChannelModel(BaseModel):
    """One default visualization recipe for a data source."""

    source: SourceModel = Field(description="Data and calibration for one input channel.")
    viz: ChannelVizModel = Field(description="Display settings for the default recipes.", default_factory=lambda data: ChannelVizModel(name=data["source"].name))
    force_remaking_files: bool = Field(default=False, description="Rebuild cached files even when they already exist.")

    @property
    def data(self) -> SourceModel:
        """Source configuration for this channel. Use `source.data` for the lazy array."""
        return self.source

    @property
    def name(self) -> str:
        """Display name from the channel’s visualization settings."""
        return self.viz.name

    @property
    def source_name(self) -> str | None:
        """Original channel label from the source metadata, if available."""
        return self.source.source_name

    def apply_viz_defaults(self, defaults: List[ChannelVizModel]) -> None:
        """Apply display templates in source index order, preferring reader labels."""
        ix = self.source.ix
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


class _SourcesView(Mapping[str, SourceModel]):
    """Resolve the current sources on every access, including edits to the model."""

    def __init__(self, dataset):
        self.dataset = dataset

    def _entries(self):
        entries = {}
        for channel in self.dataset.channels:
            source = channel.source
            entries[unique_channel_name(source.name, entries)] = source
        return entries

    def __getitem__(self, name: str) -> SourceModel:
        return self._entries()[name]

    def __iter__(self):
        return iter(self._entries())

    def __len__(self):
        return len(self.dataset.channels)


class SourceImport(BaseModel):
    """One source and its requested grid or label mesh, shared by every consumer."""
    data: SourceModel
    name: str
    slot: int = Field(ge=0)
    # A successful bind gives its consumers the same opening. Blender copies
    # this UUID with the sockets. Replacing one consumer creates a new opening.
    binding_id: str = Field(default_factory=lambda: uuid4().hex, exclude=True)
    # Keys describe requested products. Preparation fills the constructors and metadata.
    products: Products
    mesh_resolution: int = 0
    # Effective policy on the node. cache_path is the resolved artifact directory.
    cache_option: CacheOption = "IN_RAM"
    cache_root: str = ""
    cache_path: str = ""
    force_remaking_files: bool = False

    @classmethod
    def plan(cls, source: SourceModel, *, slot: int, name: str, cache_option: CacheOption = "IN_RAM",
             cache_root: str = "", grid: bool = True, mesh_resolution: int | None = None,
             force_remaking_files: bool = False):
        """Describe one binding without copying its lazy data or touching Blender."""
        products: Products = {}
        if grid:
            products["grid"] = ChannelImportModel()
        if mesh_resolution is not None:
            products["label_mesh"] = ChannelImportModel()
        data = source.model_copy(update={"affine": [row[:] for row in source.affine]})
        return cls(data=data, slot=slot, name=name, products=products, mesh_resolution=mesh_resolution or 0,
                   cache_option=cache_option, cache_root=cache_root if cache_option == "PATH" else "",
                   force_remaking_files=force_remaking_files)

    @property
    def in_ram(self) -> bool:
        return self.cache_option == "IN_RAM"

    @property
    def files_ready(self) -> bool:
        return all(product.file_backed for product in self.products.values())

    @property
    def identifier(self):
        return f"ch_id{self.slot}"


_Channel = TypeVar("_Channel", ChannelModel, SourceImport)


class _Dataset(BaseModel, Generic[_Channel]):
    channels: Annotated[List[_Channel], Field(description="Ordered channels to import. All must use the same physical unit.", min_length=1)]
    name: str | None = Field(default=None, description="Dataset name used when creating the holder.")
    cache_option: CacheOption = Field(default="IN_RAM", description="Storage mode for imported data.")
    cache_path: str = Field(default="", description="Directory used for a custom file cache.")
    dynamic_scale: bool = Field(default=False, description="Allow RAM streaming to choose the sampling resolution dynamically.")

    @property
    def unit_label(self) -> str:
        """Physical unit shared by the channels, or `unit` for an unrecognized scale."""
        return unit_label_from_value(self.channels[0].data.unit) or "unit"

    @field_validator("channels")
    def _no_different_units(cls, channels):
        units = [ch.data.unit for ch in channels]
        if len(set(units)) != 1:
            raise ValueError("All channel units need to currently be the same")
        return channels

    @property
    def intermediate_bbox(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """XYZ minimum, maximum and extent across all channels in physical units before scene placement."""
        # this is pre-loc and output transform, in channel units
        bbs = [ch.data.transformed_bbox for ch in self.channels]
        mins = np.array([min(b[i][0] for b in bbs) for i in range(3)], dtype=float)
        maxs = np.array([max(b[i][1] for b in bbs) for i in range(3)], dtype=float)
        return mins, maxs, maxs - mins

    @property
    def dataset_origin_world(self) -> np.ndarray:
        """XYZ translation that moves the dataset minimum to the origin, in physical units."""
        mins, _, _ = self.intermediate_bbox
        return -mins

    @property
    def dataset_center_world(self) -> np.ndarray:
        """XYZ center relative to the dataset minimum, in physical units before scene placement."""
        _, _, extent = self.intermediate_bbox
        return extent / 2.0

    @model_validator(mode="after")
    def _set_defaults(self):
        if not self.name:
            self.name = 'Microscopy Dataset'
        return self


class ImportBatch(_Dataset[SourceImport]):
    """Ordered source plans with dataset defaults, placement and frame bounds."""


class DatasetModel(_Dataset[ChannelModel]):
    """Editable import configuration. Pass it to `Dataset(model)` to create Blender objects.

    Validate a mapping with `model_validate` or JSON with `model_validate_json` before
    importing. File-backed recipes can be saved with `model_dump_json`. In-memory
    arrays are private runtime data and are omitted from serialized configurations.
    """

    @classmethod
    def from_file(
        cls, path: FilePath, *, resolution: Resolution | None = None,
        cache_option: CacheOption = "IN_RAM", cache_path: FilePath | None = None,
        axes_order: str | None = None,
        volume: bool | Sequence[bool | None] | None = None,
        surface: bool | Sequence[bool | None] | None = None,
        iso_threshold: float | Sequence[float | None] | None = None,
        labelmask: bool | Sequence[bool | None] | None = None,
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> "DatasetModel":
        """Read metadata and lazy levels using the same defaults as the GUI.

        Resolution is a zero-based option index. RAM defaults to dynamic
        sampling. File caches default to the last available static option.
        Set volume, surface and labelmask independently. Each visualization setting
        accepts a single value or one per channel. `None` keeps the GUI default.
        `iso_threshold` sets the normalized isovalue for enabled surfaces. Label masks require file storage.
        """
        from .api.adapters import apply_visualization_settings
        from .file_to_array.options import from_file
        from .ui.preferences import addon_preferences

        model = from_file(path, addon_preferences(), resolution=resolution, cache_option=cache_option,
                          cache_path=cache_path, axes_order=axes_order)
        apply_visualization_settings(
            model, volume=volume, surface=surface, iso_threshold=iso_threshold, labelmask=labelmask, emission=emission,
            colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
        )
        return model

    @property
    def sources(self) -> Mapping[str, SourceModel]:
        """Read the current channel sources by name, including later recipe edits."""
        return _SourcesView(self)

    @field_validator("channels", mode="before")
    @classmethod
    def _default_channels(cls, channels):
        if not isinstance(channels, Sequence):
            return channels
        return [ChannelModel(source=ch) if isinstance(ch, SourceModel) else ch for ch in channels]

    slice_cube_mode: Literal["GEOMETRY", "SHADER"] = Field(default="SHADER", description="Apply slicing in geometry or in the shader.")

    @classmethod
    def from_array(
        cls, data: Image, *, axes_order: str | None = None, name: str | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        unit: str | float = "µm", channel_names: Sequence[str] = (),
        source: FilePath | None = None, dataset_resolution: int = 0,
        internal_path: str | None = None,
        cache_option: CacheOption = "IN_RAM", cache_path: FilePath | None = None,
        volume: bool | Sequence[bool | None] | None = None,
        surface: bool | Sequence[bool | None] | None = None,
        iso_threshold: float | Sequence[float | None] | None = None,
        labelmask: bool | Sequence[bool | None] | None = None,
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> "DatasetModel":
        """Build lazy channels with XYZ pixel sizes or a homogeneous XYZ affine.

        Defaults are YX, ZYX and TCZYX for 2D, 3D and 5D arrays. File readers supply a
        reopenable source and may provide partial labels from their metadata.
        Pass one visualization value or a sequence in channel order. `None` keeps
        the channel default. Use a tuple for a shared contrast range or a list of
        exactly one range or curve per channel. `iso_threshold` sets the normalized
        isovalue for enabled surfaces.
        For label masks choose file storage, e.g. `cache_option="TEMPORARY"`.
        """
        from .api.adapters import apply_visualization_settings
        from .file_to_array.arrays import array_sources

        sources = array_sources(
            data, axes_order=axes_order, pixel_size=pixel_size, affine=affine, unit=unit,
            channel_names=channel_names, source=source, dataset_resolution=dataset_resolution,
            internal_path=internal_path,
        )
        model = cls(
            name=name, cache_option=cache_option, cache_path=str(cache_path or ""),
            channels=[ChannelModel(source=item, viz=ChannelVizModel(ix=item.ix)) for item in sources],
        )
        if source is None:
            model.apply_viz_defaults([])
        apply_visualization_settings(
            model, volume=volume, surface=surface, iso_threshold=iso_threshold, labelmask=labelmask, emission=emission,
            colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
        )
        return model

    @classmethod
    def from_image(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> "DatasetModel":
        """Map scale and translation in array order, skipping time and channel axes."""
        from .api.adapters import spatial_affine
        from .file_to_array.arrays import array_axes

        axes = array_axes(data, axes_order, channel_axis)
        return cls.from_array(
            data, name=name, axes_order=axes, channel_names=channel_names, unit=unit,
            affine=spatial_affine(axes, scale, translate),
            emission=emission, colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
        )

    @classmethod
    def from_labels(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        cache_option: FileCacheOption = "TEMPORARY", cache_path: FilePath | None = None,
    ) -> "DatasetModel":
        """Build integer labelmask meshes using temporary files by default."""
        if cache_option == "IN_RAM":
            raise ValueError("Label masks require file storage, not IN_RAM")
        if not isinstance(data, (np.ndarray, da.Array)) or data.dtype.kind not in "iub":
            raise TypeError("Labels must be an integer or boolean NumPy or Dask array")
        model = cls.from_image(
            data, name=name, channel_axis=channel_axis, axes_order=axes_order,
            channel_names=channel_names, scale=scale, translate=translate, unit=unit,
            emission=emission, colormap=colormap,
        )
        model.cache_option = cache_option
        model.cache_path = str(cache_path or "")
        for ch in model.channels:
            ch.viz.volume = False
            ch.viz.surface = False
            ch.viz.labelmask = True
        return model

    def apply_viz_defaults(self, defaults: List[ChannelVizModel]) -> None:
        """Apply display templates in source index order, preferring reader labels."""
        # Blender's name callback only runs in the UI. Keep source_name
        # intact and disambiguate labels that sanitize to the same bundle key.
        used: set[str] = set()
        for channel in self.channels:
            channel.apply_viz_defaults(defaults)
            channel.viz.name = unique_channel_name(channel.name, used)
            used.add(channel.name)

    @field_validator("channels")
    def _resolve_channels(cls, channels: list[ChannelModel]) -> list[ChannelModel]:
        # Resolve defaults after parsing so dictionaries and Python models behave alike.
        used: set[str] = set()
        for i, ch in enumerate(channels):
            if "ix" not in ch.viz.model_fields_set:
                ch = ch.model_copy(update={"viz": ch.viz._for_channel(i, ch.source.name)})
                channels[i] = ch
            name = unique_channel_name(ch.name, used)
            if name != ch.name:
                # The same SourceModel may be supplied more than once.
                channels[i] = ch.model_copy(update={"viz": ch.viz.model_copy(update={"name": name})})
            used.add(name)
        return channels


ImportLocation = Literal["ZERO", "XY_CENTER", "XYZ_CENTER"]


class SceneModel(BaseModel):
    """Scale and initial placement for imported datasets."""
    output_scale: float = Field(description="Meters represented by one Blender unit.")
    import_transform: Tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0), description="Anchor fractions along XYZ for initial holder placement.")

    if TYPE_CHECKING:
        # The before validators also accept presets. The stored fields are numeric.
        def __init__(self, *, output_scale: float | str,
                     import_transform: ImportLocation | tuple[float, float, float] = ...) -> None: ...

    def import_placement(self, input_scale: float, bbox: tuple[np.ndarray, np.ndarray, np.ndarray]) -> tuple[float, np.ndarray]:
        """Scale and origin offset before any user edits to the holder."""
        scale = float(input_scale) / self.output_scale
        # Origin preserves source coordinates. Center modes anchor the bounds.
        mins, _, extent = bbox
        offset = -np.asarray(self.import_transform) * extent if any(self.import_transform) else mins
        return scale, offset * scale

    @field_validator("output_scale", mode="before")
    def _parse_output_scale(cls, v):
        return cls.output_scale_value(v)

    @field_validator("import_transform", mode="before", json_schema_input_type=ImportLocation | tuple[float, float, float])
    def _parse_import_transform(cls, value):
        if isinstance(value, str):
            return {
                "ZERO": (0.0, 0.0, 0.0),
                "XY_CENTER": (0.5, 0.5, 0.0),
                "XYZ_CENTER": (0.5, 0.5, 0.5),
            }[value]
        return tuple(float(component) for component in value)

    @classmethod
    def output_scale_value(cls, value: str | float) -> float:
        """Resolve a scale preset or numeric scale to meters per Blender unit."""
        return output_scale_for_import_scale(value)
