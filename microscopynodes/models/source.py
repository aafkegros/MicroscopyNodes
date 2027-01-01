"""Lazy channel selection, spatial calibration and source metadata."""
from collections.abc import Sequence
from os import PathLike
from typing import Any, List, Tuple

from dask import array as da
import numpy as np
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

from .units import unit_value
from .names import sanitize_channel_name, validate_channel_name
from .types import Affine, FilePath, Image, PixelSize, Resolution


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
        from ..io.metadata import read_source_options, select_source
        from ..ui.preferences import addon_preferences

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
        from ..io.arrays import array_sources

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
    _storage_chunks: tuple[int, ...] | None = PrivateAttr(default=None)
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
            from ..io.readers import open_source_array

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


def source_model(
    source: SourceModel | FilePath | Image, *, channel: int | None, axes_order: str | None,
    resolution: Resolution | None, pixel_size: PixelSize | None, affine: Affine | None,
    scale: Sequence[float] | None, translate: Sequence[float] | None, unit: str | float | None,
) -> SourceModel:
    """Select and calibrate one source for creation or replacement, independent of its binding."""
    if resolution is not None and resolution != "dynamic" and type(resolution) is not int:
        raise ValueError("Expected a zero-based resolution or 'dynamic'")
    level = resolution if isinstance(resolution, int) else None
    calibrated = any(v is not None for v in (pixel_size, affine, scale, translate, unit))
    if isinstance(source, SourceModel):
        if calibrated or channel is not None or axes_order is not None:
            raise TypeError("Only name, resolution and storage can be supplied with a SourceModel")
        if level is not None and level != source.dataset_resolution:
            raise ValueError("Pass a file path to select a different SourceModel resolution")
        return source

    index = 0 if channel is None else channel
    if isinstance(source, (str, PathLike)):
        if calibrated:
            raise TypeError("File sources use the reader's calibration")
        return SourceModel.from_file(source, channel=index, axes_order=axes_order, resolution=level)
    if not isinstance(source, Image):
        raise TypeError("Pass a file, array or SourceModel. Use an existing import's .o.grid directly.")
    if level not in (None, 0):
        raise TypeError("An array has only resolution 0")
    if scale is not None or translate is not None:
        from ..io.arrays import array_axes

        if pixel_size is not None or affine is not None:
            raise ValueError("Use scale and translate separately from pixel_size or affine")
        affine = spatial_affine(array_axes(source, axes_order), scale, translate)
    return SourceModel.from_array(source, channel=index, axes_order=axes_order,
                                  pixel_size=pixel_size, affine=affine, unit="µm" if unit is None else unit)


def spatial_affine(
    axes: str, scale: Sequence[float] | None, translate: Sequence[float] | None,
) -> list[list[float]]:
    """Read spatial vectors in array order, skipping time and channel axes."""
    spatial = [axis for axis in axes if axis in "xyz"]

    def xyz(values: Sequence[float], name: str) -> dict[str, float]:
        vector = np.asarray(values, dtype=float)
        if vector.shape != (len(spatial),) or not np.isfinite(vector).all():
            raise ValueError(f"{name} requires {len(spatial)} finite spatial values in array order")
        return dict(zip(spatial, vector))

    sizes = xyz(scale, "scale") if scale is not None else dict.fromkeys(spatial, 1.0)
    xy = (sizes["x"], sizes["y"])
    result = SourceModel.affine_from_pixel_size(
        (*xy, sizes["z"]) if "z" in sizes else xy, axes_order=axes,
    )
    if translate is not None:
        for axis, value in xyz(translate, "translate").items():
            result["xyz".index(axis)][3] = value
    return result
