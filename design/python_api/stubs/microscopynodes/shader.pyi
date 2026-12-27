"""Configuration values and live handles into a representation's shared material."""
from contextlib import AbstractContextManager
from typing import Literal
from cmap import Colormap, ColormapLike
from bpy.types import (
    Material, NodeFrame, ShaderNodeAttribute, ShaderNodeBsdfPrincipled, ShaderNodeGroup,
    ShaderNodeTree, ShaderNodeValToRGB,
)
from nodebpy.builder import ColorSocket, FloatSocket, ShaderSocket
from .models import Contrast, Limits

AlphaMode = Literal["Linear Alpha", "Constant Alpha"]

class VolumeShader:
    """Detached settings. Unspecified fields leave the current settings unchanged."""
    colormap: ColormapLike | Colormap | None
    contrast_limits: Contrast | None
    alpha_limits: Limits | None
    opacity: float | None
    emission: bool | None
    alpha_mode: AlphaMode | None
    def __init__(
        self, colormap: ColormapLike | Colormap | None = None, contrast_limits: Contrast | None = None,
        alpha_limits: Limits | None = None, opacity: float | None = None,
        emission: bool | None = None, alpha_mode: AlphaMode | None = None,
    ) -> None: ...

class MeshShader:
    """Use attribute to shade a projected signal instead of the default mesh value."""
    attribute: str | None
    colormap: ColormapLike | Colormap | None
    emission: bool | None
    def __init__(self, attribute: str | None = None, colormap: ColormapLike | Colormap | None = None,
                 emission: bool | None = None) -> None: ...

class _Branch:
    @property
    def material(self) -> Material: ...
    @property
    def node_tree(self) -> ShaderNodeTree: ...
    @property
    def frame(self) -> NodeFrame: ...
    @property
    def attribute(self) -> ShaderNodeAttribute: ...
    @property
    def color_lut(self) -> ShaderNodeValToRGB: ...
    @property
    def colormap(self) -> Colormap: ...
    @colormap.setter
    def colormap(self, palette: ColormapLike | Colormap) -> None: ...
    @property
    def slot(self) -> int: ...

class VolumeBranch(_Branch):
    @property
    def contrast(self) -> ShaderNodeValToRGB: ...
    @property
    def alpha_ramp(self) -> ShaderNodeValToRGB: ...
    @property
    def volume_alpha(self) -> ShaderNodeGroup: ...
    @property
    def microscopy_shading(self) -> ShaderNodeGroup: ...
    contrast_limits: Contrast
    alpha_limits: Limits
    opacity: float
    emission: bool
    alpha_mode: AlphaMode
    def apply(self, style: VolumeShader) -> None: ...
    def copy(self) -> VolumeShader:
        """Snapshot managed settings without copying links or custom nodes."""
        ...
    def edit(self) -> AbstractContextManager[VolumeShaderEdit]: ...

class MeshBranch(_Branch):
    emission: bool
    @property
    def signal_attribute(self) -> ShaderNodeAttribute | None: ...
    @property
    def principled(self) -> ShaderNodeBsdfPrincipled: ...
    @property
    def filter(self) -> ShaderNodeGroup: ...
    def apply(self, style: MeshShader) -> None: ...
    def copy(self) -> MeshShader: ...
    def edit(self) -> AbstractContextManager[ShaderEdit]: ...

class ShaderEdit:
    """Reads yield upstream sockets. Assignment rewires this branch only."""
    @property
    def intensity(self) -> FloatSocket: ...
    color: ColorSocket
    output: ShaderSocket

class VolumeShaderEdit(ShaderEdit):
    contrast_input: FloatSocket
    alpha: FloatSocket
