from typing import TYPE_CHECKING

import bpy
from nodebpy import shader as s
from nodebpy.builder import (
    CustomShaderGroup, FloatSocket, SocketAccessor, VectorSocket,
)
from nodebpy.types import InputFloat, InputVector


class ElementWiseCompare(CustomShaderGroup):
    """Compare each vector component with a scalar using the chosen math operation."""

    _name = "Element-wise"

    class _Inputs(SocketAccessor):
        vector: VectorSocket
        value: FloatSocket

    class _Outputs(SocketAccessor):
        vector: VectorSocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        operation: str = "LESS_THAN",
        vector: InputVector = (0.0, 0.0, 0.0),
        value: InputFloat = 0.0,
    ):
        self.operation = operation
        super().__init__(**{
            "Vector": vector,
            "Value": value,
        })

    def _group_name(self) -> str:
        if self.operation not in bpy.types.ShaderNodeMath.bl_rna.properties["operation"].enum_items:
            raise ValueError(f"Unknown shader math operation: {self.operation}")
        return f"{self._name} {self.operation}"

    @classmethod
    def create_group(cls, operation: str = "LESS_THAN") -> bpy.types.ShaderNodeTree:
        """Build the same variant without inserting a shader node."""
        group = cls.__new__(cls)
        group.operation = operation
        return group._create_group()

    def _build_group(self, tree):
        tree._arrange = "simple"
        vector = tree.inputs.vector("Vector", (0.0, 0.0, 0.0))
        value = tree.inputs.float("Value", 0.0)
        result = tree.outputs.vector("Vector")

        components = s.SeparateXYZ(vector)
        comparisons = [
            s.Math(component, value, operation=self.operation)
            for component in (components.o.x, components.o.y, components.o.z)
        ]
        s.CombineXYZ(*comparisons) >> result
