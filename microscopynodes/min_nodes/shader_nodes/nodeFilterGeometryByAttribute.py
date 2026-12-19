from typing import TYPE_CHECKING

from nodebpy import shader as s
from nodebpy.builder import (
    CustomShaderGroup, FloatSocket, ShaderSocket, SocketAccessor,
)
from nodebpy.types import InputFloat, InputShader


class FilterGeometryByAttribute(CustomShaderGroup):
    """Restrict a shader to geometry selected by a float attribute."""

    _name = "Filter Geometry by Attribute"

    class _Inputs(SocketAccessor):
        shader: ShaderSocket
        attribute: FloatSocket

    class _Outputs(SocketAccessor):
        shader: ShaderSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        shader: InputShader = None,
        attribute: InputFloat = 0.0,
    ):
        super().__init__(**{
            "Shader": shader,
            "Attribute": attribute,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        result = tree.outputs.shader("Shader")
        shader = tree.inputs.shader("Shader")
        attribute = tree.inputs.float("Attribute", 0.0)

        transparent = s.TransparentBSDF((0.0, 0.0, 0.0, 1.0))
        s.MixShader(attribute > 0.5, transparent, shader) >> result
