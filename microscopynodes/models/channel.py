"""Visualization defaults and their association with a source."""
from typing import List, Literal

from cmap import Colormap
from pydantic import BaseModel, Field, field_validator, model_validator

from .names import sanitize_channel_name, validate_channel_name
from .shader import MeshShader, VolumeShader, contrast_stops, default_colormap
from .source import SourceModel
from .types import Contrast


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
    mesher: Literal["openvdb", "zmesh"] | None = Field(default=None, description="Label mesher. None uses the storage default.")
    adaptivity: float | None = Field(default=None, ge=0, le=1, description="OpenVDB adaptivity. Zero retains full detail.")
    reduction_factor: int | None = Field(default=None, strict=True, ge=0, lt=2**31, description="Marching Cubes triangle reduction factor. Zero disables simplification.")
    max_error: float | None = Field(default=None, ge=0, allow_inf_nan=False, description="Maximum simplification error in sampled voxels.")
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
