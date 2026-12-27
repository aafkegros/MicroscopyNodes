from collections.abc import Sequence
from typing import TYPE_CHECKING, overload

import bpy
from nodebpy import shader as s
from nodebpy.builder import (
    CustomShaderGroup, ShaderSocket, SocketAccessor, Socket,
)
from nodebpy.types import InputShader


class AddShaders(CustomShaderGroup):
    """Sum shader branches using a balanced tree with numbered inputs."""

    _name = "Add Shaders"

    class _Inputs(SocketAccessor):
        if TYPE_CHECKING:
            @overload
            def __getitem__(self, key: slice) -> list[Socket]: ...
            @overload
            def __getitem__(self, key: str | int) -> ShaderSocket: ...

            def __getitem__(self, key: str | int | slice) -> Socket | list[Socket]:
                return super().__getitem__(key)

    class _Outputs(SocketAccessor):
        shader: ShaderSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(self, count: int = 10, *, shaders: Sequence[InputShader] = ()):
        self.count = max(1, int(count))
        if len(shaders) > self.count:
            raise ValueError("More shaders supplied than input slots")
        super().__init__(**{str(i): shader for i, shader in enumerate(shaders)})

    def _group_name(self) -> str:
        return f"{self._name} {self.count}"

    @classmethod
    def create_group(cls, count: int = 10) -> bpy.types.ShaderNodeTree:
        """Build the same variant without inserting a shader node."""
        group = cls.__new__(cls)
        group.count = max(1, int(count))
        return group._create_group()

    def _build_group(self, tree):
        tree._arrange = "simple"
        shader = tree.outputs.shader("Shader")
        self._combine(tree) >> shader

    def _combine(self, tree):
        branches = [tree.inputs.shader(str(i)) for i in range(self.count)]
        while len(branches) > 1:
            pairs = zip(branches[::2], branches[1::2])
            combined = [s.AddShader(left, right).o.shader for left, right in pairs]
            if len(branches) % 2:
                combined.append(branches[-1])
            branches = combined
        return branches[0]
