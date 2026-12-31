"""Dataset configuration, source lookup and shared physical bounds."""
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Generic, List, Literal, Protocol, TypeVar

from cmap import Colormap
from dask import array as da
import numpy as np
from pydantic import BaseModel, Field, field_validator, model_validator

from .units import unit_label_from_value
from .channel import ChannelModel, ChannelVizModel
from .names import unique_channel_name
from .source import SourceModel, spatial_affine
from .types import (
    Affine, CacheOption, ColormapLike, Contrast, FilePath, Image, PixelSize, Resolution,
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


# Public channels and preparation jobs both supply source data. Pydantic
# validates the concrete channel type on each specialization.
if TYPE_CHECKING:
    class _HasSource(Protocol):
        @property
        def data(self) -> SourceModel: ...

    _Channel = TypeVar("_Channel", bound=_HasSource)
else:
    _Channel = TypeVar("_Channel")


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
        `iso_threshold` sets the normalized isovalue for enabled surfaces.
        """
        from ..io.metadata import from_file
        from ..ui.preferences import addon_preferences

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
        """
        from ..io.arrays import array_sources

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
        from ..io.arrays import array_axes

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
        mesher: Literal["openvdb", "zmesh"] | Sequence[Literal["openvdb", "zmesh"] | None] | None = None,
        adaptivity: float | Sequence[float | None] | None = None,
        reduction_factor: int | Sequence[int | None] | None = None,
        max_error: float | Sequence[float | None] | None = None,
        resolution: Literal[0, "dynamic"] | None = None,
        cache_option: CacheOption = "TEMPORARY", cache_path: FilePath | None = None,
    ) -> "DatasetModel":
        """Build integer labelmask meshes using temporary files by default."""
        if resolution not in ("dynamic", None) and (type(resolution) is not int or resolution != 0):
            raise ValueError("An array has only resolution 0")
        if resolution == "dynamic" and cache_option != "IN_RAM":
            raise ValueError("Dynamic resolution requires IN_RAM storage")
        if not isinstance(data, (np.ndarray, da.Array)) or data.dtype.kind not in "iub":
            raise TypeError("Labels must be an integer or boolean NumPy or Dask array")
        model = cls.from_image(
            data, name=name, channel_axis=channel_axis, axes_order=axes_order,
            channel_names=channel_names, scale=scale, translate=translate, unit=unit,
            emission=emission, colormap=colormap,
        )
        model.cache_option = cache_option
        model.cache_path = str(cache_path or "")
        model.dynamic_scale = cache_option == "IN_RAM" and resolution != 0
        apply_visualization_settings(model, mesher=mesher, adaptivity=adaptivity,
                                     reduction_factor=reduction_factor, max_error=max_error)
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


def channel_values(value, count, name):
    """Expand a shared setting or require one explicit entry for each channel."""
    shared_range = (
        name == "contrast_limits" and isinstance(value, tuple)
        and len(value) == 2 and all(np.isscalar(bound) for bound in value)
    )
    if shared_range or isinstance(value, (str, Colormap)) or np.isscalar(value):
        return [value] * count
    if not isinstance(value, (Sequence, np.ndarray)) or len(value) != count:
        raise ValueError(f"{name} requires one value per channel ({count})")
    return value


def apply_visualization_settings(
    model: DatasetModel, *,
    volume: bool | Sequence[bool | None] | None = None,
    surface: bool | Sequence[bool | None] | None = None,
    iso_threshold: float | Sequence[float | None] | None = None,
    labelmask: bool | Sequence[bool | None] | None = None,
    mesher: Literal["openvdb", "zmesh"] | Sequence[Literal["openvdb", "zmesh"] | None] | None = None,
    adaptivity: float | Sequence[float | None] | None = None,
    reduction_factor: int | Sequence[int | None] | None = None,
    max_error: float | Sequence[float | None] | None = None,
    emission: bool | Sequence[bool | None] | None = None,
    colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
    contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
    opacity: float | Sequence[float | None] | None = None,
) -> None:
    """Override only explicit values after resolving reader and channel defaults."""
    settings = dict(
        mesher=mesher, adaptivity=adaptivity, reduction_factor=reduction_factor, max_error=max_error,
        volume=volume, surface=surface, iso_threshold=iso_threshold, labelmask=labelmask,
        emission=emission, colormap=colormap, contrast_limits=contrast_limits, opacity=opacity,
    )
    count = len(model.channels)
    overrides = {
        ("cmap" if name == "colormap" else name): channel_values(value, count, name)
        for name, value in settings.items() if value is not None
    }
    if not overrides:
        return
    for i, channel in enumerate(model.channels):
        changes = {key: values[i] for key, values in overrides.items() if values[i] is not None}
        # cmap's Pydantic parser treats dictionaries as serialized colormaps.
        # Its constructor also accepts position-to-color mappings and other gradients.
        if "cmap" in changes and not isinstance(changes["cmap"], Colormap):
            changes["cmap"] = Colormap(changes["cmap"])
        if changes:
            channel.viz = ChannelVizModel.model_validate({**dict(channel.viz), **changes})
