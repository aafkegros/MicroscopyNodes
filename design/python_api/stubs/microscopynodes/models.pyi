"""Public subset of native models and array adapter fields."""
from collections.abc import Sequence
from os import PathLike
from typing import Generic, Literal, TypeAlias, TypeVar

from cmap import Colormap
from dask.array import Array
from numpy import ndarray
from pydantic import BaseModel

Image: TypeAlias = ndarray | Array
Path: TypeAlias = str | PathLike[str]
Affine: TypeAlias = Sequence[Sequence[float]] | ndarray
Palette: TypeAlias = str | Colormap
Limits: TypeAlias = tuple[float, float]
Stop: TypeAlias = tuple[float, float]
Contrast: TypeAlias = Limits | list[Stop]
Resolution: TypeAlias = int | Literal["dynamic"]
PixelSize: TypeAlias = float | tuple[float, float] | tuple[float, float, float]
_T = TypeVar("_T", covariant=True)

class PerChannel(Generic[_T]):
    """One explicit value per source, in source order."""
    def __init__(self, values: Sequence[_T]) -> None: ...
    @property
    def values(self) -> Sequence[_T]: ...

Cache: TypeAlias = Literal["IN_RAM", "TEMPORARY", "PATH", "WITH_PROJECT"]

class ChannelImportModel(BaseModel):
    """Node inputs and display statistics filled by the selected backend."""
    constructors: list[dict[str, object]]
    metadata: dict[str, object]
    @property
    def file_backed(self) -> bool: ...

class GeneratedImportsModel(BaseModel):
    volume: ChannelImportModel
    surface: ChannelImportModel
    labelmask: ChannelImportModel

class ChannelDataModel(BaseModel):
    """Source axes include c if present. The lazy channel view excludes c."""
    @staticmethod
    def affine_from_pixel_size(pixel_size: PixelSize, *, axes_order: str) -> list[list[float]]: ...
    ix: int
    source: str
    internal_path: str | None
    dataset_resolution: int
    axes_order: str
    source_axes_order: str | None
    affine: list[list[float]]
    unit: float
    frame_start: int | None
    frame_end: int | None
    def __init__(
        self, *, ix: int, source: str, axes_order: str, unit: str | float,
        dataset_resolution: int = 0, source_axes_order: str | None = None,
        affine: Affine = ..., internal_path: str | None = None,
        frame_start: int | None = None, frame_end: int | None = None,
    ) -> None: ...
    @property
    def data(self) -> Array: ...
    @property
    def affine_matrix(self) -> ndarray: ...

class ChannelVizModel(BaseModel):
    """Representation defaults and optional volume controls."""
    ix: int
    name: str
    volume: bool
    surface: bool
    labelmask: bool
    emission: bool
    cmap: Palette | None
    contrast_limits: Contrast | None
    opacity: float | None
    def __init__(
        self, *, ix: int = 0, name: str | None = None, volume: bool = True,
        surface: bool = False, labelmask: bool = False, emission: bool = True,
        cmap: Palette | None = None, contrast_limits: Contrast | None = None,
        opacity: float | None = None,
    ) -> None: ...

class SourceModel(BaseModel):
    """Source configuration shared by the representations of one acquired channel."""
    data: ChannelDataModel
    viz: ChannelVizModel
    source_name: str | None
    cache_path: str
    generated: GeneratedImportsModel
    dataset_ix: int | None
    def __init__(
        self, *, data: ChannelDataModel, viz: ChannelVizModel,
        source_name: str | None = None, cache_path: str = "",
        generated: GeneratedImportsModel = ..., dataset_ix: int | None = None,
    ) -> None: ...
    @classmethod
    def from_file(
        cls, path: Path, *, channel: int = 0, name: str | None = None,
        resolution: int | None = None, axes_order: str | None = None,
    ) -> SourceModel:
        """Select one physical source channel without realizing a dataset."""
        ...
    @classmethod
    def from_array(
        cls, data: Image, *, name: str | None = None, axes_order: str | None = None, channel: int = 0,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        unit: str | float = "µm",
    ) -> SourceModel:
        """Select one channel using the same calibration as DatasetModel.from_array."""
        ...
    @property
    def identifier(self) -> str: ...
    @property
    def name(self) -> str: ...

class DatasetModel(BaseModel):
    """Editable import request. Construction creates no scene objects."""
    name: str
    channels: list[SourceModel]
    cache_option: Cache
    cache_path: str
    dynamic_scale: bool
    slice_cube_mode: Literal["GEOMETRY", "SHADER"]
    def __init__(
        self, *, channels: list[SourceModel], name: str | None = None,
        cache_option: Cache = "IN_RAM", cache_path: str = "",
        dynamic_scale: bool = False, slice_cube_mode: Literal["GEOMETRY", "SHADER"] = ...,
    ) -> None: ...
    @classmethod
    def from_file(
        cls, path: Path, *, resolution: Resolution | None = None,
        cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
        axes_order: str | None = None,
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
    ) -> DatasetModel:
        """Use XYZ pixel_size or a homogeneous XYZ affine, never both."""
        ...
    @classmethod
    def from_image(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        colormap: Palette | Sequence[Palette] | None = None,
        contrast_limits: Contrast | PerChannel[Contrast] | None = None,
        opacity: float | Sequence[float] | None = None,
    ) -> DatasetModel:
        """Spatial parameters follow the array's spatial axes, skipping t and c."""
        ...
    @classmethod
    def from_labels(
        cls, data: Image, *, name: str | None = None,
        channel_axis: int | None = None, axes_order: str | None = None,
        channel_names: Sequence[str] = (), scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
        colormap: Palette | Sequence[Palette] | None = None,
        cache_option: Cache = "TEMPORARY", cache_path: Path | None = None,
    ) -> DatasetModel:
        """Configure integer label data for labelmask meshes."""
        ...

class SceneModel(BaseModel):
    output_scale: float
    import_transform: tuple[float, float, float]
    def __init__(self, *, output_scale: float | str,
                 import_transform: str | tuple[float, float, float] = ...) -> None: ...
