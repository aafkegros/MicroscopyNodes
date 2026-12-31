"""Public subset of native models and array adapter fields."""
from collections.abc import Mapping, Sequence
from os import PathLike
from typing import Literal, TypeAlias

from cmap import Colormap, ColormapLike
from dask.array import Array
from numpy import dtype, ndarray
from pydantic import BaseModel
from .shader import MeshShader, VolumeShader

Image: TypeAlias = ndarray | Array
Path: TypeAlias = str | PathLike[str]
Affine: TypeAlias = Sequence[Sequence[float]] | ndarray
Limits: TypeAlias = tuple[float, float]
Stop: TypeAlias = tuple[float, float]
Contrast: TypeAlias = Limits | list[Stop]
Resolution: TypeAlias = int | Literal["dynamic"]
PixelSize: TypeAlias = float | tuple[float, float] | tuple[float, float, float]
FileCacheOption: TypeAlias = Literal["TEMPORARY", "PATH", "WITH_PROJECT"]
Cache: TypeAlias = Literal["IN_RAM", FileCacheOption]
ImportLocation: TypeAlias = Literal["ZERO", "XY_CENTER", "XYZ_CENTER"]

class SourceModel(BaseModel):
    """Source axes include c if present. The lazy channel view excludes c."""
    @staticmethod
    def affine_from_pixel_size(pixel_size: PixelSize, *, axes_order: str) -> list[list[float]]: ...
    name: str
    source_name: str | None
    ix: int
    source: str
    internal_path: str | None
    mask_path: str | None
    min_rescale_xyz: tuple[float, float, float]
    dataset_resolution: int
    axes_order: str
    source_axes_order: str | None
    affine: list[list[float]]
    unit: float
    frame_start: int | None
    frame_end: int | None
    def __init__(
        self, *, ix: int, source: str, axes_order: str, unit: str | float,
        name: str = "", source_name: str | None = None,
        dataset_resolution: int, source_axes_order: str | None = None,
        affine: Affine = ..., internal_path: str | None = None, mask_path: str | None = None,
        min_rescale_xyz: tuple[float, float, float] = ...,
        frame_start: int | None = None, frame_end: int | None = None,
    ) -> None: ...
    @property
    def data(self) -> Array: ...
    @property
    def affine_matrix(self) -> ndarray: ...
    @property
    def is_anonymous(self) -> bool: ...
    @property
    def mask(self) -> ndarray | None: ...
    @property
    def channel_axis(self) -> int | None: ...
    @property
    def data_shape(self) -> tuple[int, ...]: ...
    @property
    def data_dtype(self) -> dtype: ...
    @property
    def intrinsic_bbox(self) -> tuple[Limits, Limits, Limits]: ...
    @property
    def transformed_bbox(self) -> tuple[Limits, ...]: ...
    def holder_affine(self, dataset_origin: ndarray) -> ndarray: ...

    @classmethod
    def from_file(
        cls, path: Path, *, channel: int = 0, name: str | None = None,
        resolution: int | None = None, axes_order: str | None = None,
    ) -> SourceModel:
        """Select one physical source channel without realizing a dataset."""
        ...
    @classmethod
    def from_array(
        cls, data: Image, *, channel: int = 0, name: str | None = None, axes_order: str | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        unit: str | float = "µm",
    ) -> SourceModel:
        """Select one channel using the same calibration as DatasetModel.from_array."""
        ...

class ChannelVizModel(BaseModel):
    """Representation defaults and optional volume controls."""
    ix: int
    name: str
    volume: bool
    surface: bool
    iso_threshold: float | None
    labelmask: bool
    emission: bool
    cmap: Colormap
    surf_resolution: int
    mesher: Literal["openvdb", "zmesh"] | None
    adaptivity: float | None
    reduction_factor: int | None
    max_error: float | None
    contrast_limits: Contrast | None
    opacity: float | None
    @property
    def volume_shader(self) -> VolumeShader: ...
    @property
    def mesh_shader(self) -> MeshShader: ...
    def __init__(
        self, *, ix: int = 0, name: str | None = None, volume: bool = True,
        surface: bool = False, iso_threshold: float | None = None, labelmask: bool = False, emission: bool = True,
        mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
        reduction_factor: int | None = None, max_error: float | None = None,
        cmap: ColormapLike | Colormap | None = None, surf_resolution: int = 0, contrast_limits: Contrast | None = None,
        opacity: float | None = None,
    ) -> None: ...

class ChannelModel(BaseModel):
    """Default visualization for a source."""
    source: SourceModel
    viz: ChannelVizModel
    force_remaking_files: bool
    @property
    def data(self) -> SourceModel: ...
    @property
    def source_name(self) -> str | None: ...
    def apply_viz_defaults(self, defaults: list[ChannelVizModel]) -> None: ...
    @property
    def name(self) -> str: ...
    def __init__(self, *, source: SourceModel, viz: ChannelVizModel = ...,
                 force_remaking_files: bool = False) -> None: ...

class DatasetModel(BaseModel):
    """Editable import request. Construction creates no scene objects."""
    name: str
    channels: list[ChannelModel]
    @property
    def sources(self) -> Mapping[str, SourceModel]: ...
    @property
    def unit_label(self) -> str: ...
    @property
    def intermediate_bbox(self) -> tuple[ndarray, ndarray, ndarray]: ...
    @property
    def dataset_origin_world(self) -> ndarray: ...
    @property
    def dataset_center_world(self) -> ndarray: ...
    def apply_viz_defaults(self, defaults: list[ChannelVizModel]) -> None: ...
    cache_option: Cache
    cache_path: str
    dynamic_scale: bool
    slice_cube_mode: Literal["GEOMETRY", "SHADER"]
    def __init__(
        self, *, channels: Sequence[SourceModel | ChannelModel], name: str | None = None,
        cache_option: Cache = "IN_RAM", cache_path: str = "",
        dynamic_scale: bool = False, slice_cube_mode: Literal["GEOMETRY", "SHADER"] = ...,
    ) -> None: ...
    @classmethod
    def from_file(
        cls, path: Path, *, resolution: Resolution | None = None,
        cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
        axes_order: str | None = None,
        volume: bool | Sequence[bool | None] | None = None,
        surface: bool | Sequence[bool | None] | None = None,
        iso_threshold: float | Sequence[float | None] | None = None,
        labelmask: bool | Sequence[bool | None] | None = None,
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> DatasetModel:
        """Use the reader's metadata and the GUI's default scale unless overridden."""
        ...
    @classmethod
    def from_array(
        cls, data: Image, *, axes_order: str | None = None, name: str | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        unit: str | float = "µm",
        channel_names: Sequence[str] = (), source: Path | None = None,
        dataset_resolution: int = 0, internal_path: str | None = None,
        cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
        volume: bool | Sequence[bool | None] | None = None,
        surface: bool | Sequence[bool | None] | None = None,
        iso_threshold: float | Sequence[float | None] | None = None,
        labelmask: bool | Sequence[bool | None] | None = None,
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> DatasetModel:
        """Use XYZ pixel_size or a homogeneous XYZ affine, never both."""
        ...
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
    ) -> DatasetModel:
        """Spatial parameters follow the array's spatial axes, skipping t and c."""
        ...
    @classmethod
    def from_labels(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        mesher: Literal["openvdb", "zmesh"] | Sequence[Literal["openvdb", "zmesh"] | None] | None = None,
        adaptivity: float | Sequence[float | None] | None = None,
        reduction_factor: int | Sequence[int | None] | None = None,
        max_error: float | Sequence[float | None] | None = None,
        resolution: Literal[0, "dynamic"] | None = None,
        cache_option: Cache = "TEMPORARY", cache_path: Path | None = None,
    ) -> DatasetModel:
        """Configure integer label data for labelmask meshes."""
        ...

class SceneModel(BaseModel):
    @classmethod
    def output_scale_value(cls, value: str | float) -> float: ...
    def import_placement(self, input_scale: float, bbox: tuple[ndarray, ndarray, ndarray]) -> tuple[float, ndarray]: ...
    output_scale: float
    import_transform: tuple[float, float, float]
    def __init__(self, *, output_scale: float | str,
                 import_transform: ImportLocation | tuple[float, float, float] = ...) -> None: ...
