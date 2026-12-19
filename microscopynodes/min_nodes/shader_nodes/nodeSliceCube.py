from typing import TYPE_CHECKING

from nodebpy import shader as s
from nodebpy.builder import (
    BooleanSocket, CustomShaderGroup, ShaderSocket, SocketAccessor, VectorSocket,
)
from nodebpy.types import InputBoolean, InputShader, InputVector

from .nodeElementWiseCompare import ElementWiseCompare


class SliceCube(CustomShaderGroup):
    """Clip a shader using coordinates relative to the slicing cube."""

    _name = "Slice Cube"

    class _Inputs(SocketAccessor):
        shader: ShaderSocket
        slicing_object: VectorSocket
        invert: BooleanSocket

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
        slicing_object: InputVector = (0.0, 0.0, 0.0),
        invert: InputBoolean = False,
    ):
        super().__init__(**{
            "Shader": shader,
            "Slicing Object": slicing_object,
            "Invert": invert,
        })

    def _build_group(self, tree):
        tree._arrange = "simple"
        shader = tree.inputs.shader("Shader")
        slicing_object = tree.inputs.vector("Slicing Object", (0.0, 0.0, 0.0))
        invert = tree.inputs.boolean("Invert", False)
        result = tree.outputs.shader("Shader")

        below = ElementWiseCompare("LESS_THAN", slicing_object, -1.0).props(width=250)
        above = ElementWiseCompare("GREATER_THAN", slicing_object, 1.0).props(width=250)
        inside = s.Math.compare(below.o.vector + above.o.vector, 0.0, 0.1)
        visible = s.Math.compare(s.Math.less_than(invert, 0.5), inside)
        s.MixShader(visible, s.TransparentBSDF(), shader) >> result
