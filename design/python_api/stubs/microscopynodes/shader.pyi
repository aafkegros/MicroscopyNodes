"""Configuration values and live handles into a representation's shared material."""
from contextlib import AbstractContextManager
from typing import Literal
from bpy.types import (
    Material, NodeFrame, ShaderNodeAttribute, ShaderNodeGroup,
    ShaderNodeTree, ShaderNodeValToRGB,
)
from nodebpy.builder import ColorSocket, FloatSocket, ShaderSocket
from .models import Contrast, Limits, Palette

AlphaMode = Literal["Linear Alpha", "Constant Alpha"]

class VolumeShader:
    """Detached settings. Unspecified fields leave the current settings unchanged."""
    colormap: Palette | None
    contrast_limits: Contrast | None
    alpha_limits: Limits | None
    opacity: float | None
    emission: bool | None
    alpha_mode: AlphaMode | None
    def __init__(
        self, *, colormap: Palette | None = None, contrast_limits: Contrast | None = None,
        alpha_limits: Limits | None = None, opacity: float | None = None,
        emission: bool | None = None, alpha_mode: AlphaMode | None = None,
    ) -> None: ...

class MeshShader:
    """Use attribute to shade a projected signal instead of the default mesh value."""
    attribute: str | None
    colormap: Palette | None
    emission: bool | None
    def __init__(self, *, attribute: str | None = None, colormap: Palette | None = None,
                 emission: bool | None = None) -> None: ...

class _Branch:
    material: Material
    node_tree: ShaderNodeTree
    frame: NodeFrame
    attribute: ShaderNodeAttribute
    color_lut: ShaderNodeValToRGB
    colormap: Palette
    @property
    def slot(self) -> int: ...

class VolumeBranch(_Branch):
    contrast: ShaderNodeValToRGB
    alpha_ramp: ShaderNodeValToRGB
    volume_alpha: ShaderNodeGroup
    microscopy_shading: ShaderNodeGroup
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
    signal_attribute: ShaderNodeAttribute | None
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
