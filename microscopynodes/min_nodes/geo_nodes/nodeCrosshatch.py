from typing import TYPE_CHECKING

from nodebpy.builder import (
    CustomGeometryGroup, FloatSocket, GeometrySocket, SocketAccessor,
)
from nodebpy.types import InputFloat


class Crosshatch(CustomGeometryGroup):
    """Build a cross-shaped tick mark for the scale grid."""

    _name = "crosshatch"

    class _Inputs(SocketAccessor):
        size: FloatSocket
        thickness: FloatSocket

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        size: InputFloat = 15.0,
        thickness: InputFloat = 3.0,
    ):
        super().__init__(**{
            "size": size,
            "thickness": thickness,
        })

    def _build_group(self, tree):
        tree._arrange = None  # Preserve the authored node positions.
        node_group = tree.tree
        links = node_group.links
        interface = node_group.interface

        interface.new_socket("size", in_out="INPUT", socket_type='NodeSocketFloat')
        interface.items_tree[-1].default_value = 15.0
        interface.items_tree[-1].min_value = 0.0
        interface.items_tree[-1].max_value = 3.4028234663852886e+38
        interface.items_tree[-1].attribute_domain = 'POINT'

        interface.new_socket("thickness", in_out="INPUT", socket_type='NodeSocketFloat')
        interface.items_tree[-1].default_value = 3.0
        interface.items_tree[-1].min_value = 0.0
        interface.items_tree[-1].max_value = 3.4028234663852886e+38
        interface.items_tree[-1].attribute_domain = 'POINT'

        group_input = node_group.nodes.new("NodeGroupInput")
        group_input.location = (-1000, 0)

        tick_size = node_group.nodes.new("ShaderNodeMath")
        tick_size.operation = "DIVIDE"
        tick_size.location = (-500, -500)
        tick_size.label = "tick length per direction"
        links.new(group_input.outputs.get("size"), tick_size.inputs[0])
        tick_size.inputs[1].default_value = 100

        tick_thickness = node_group.nodes.new("ShaderNodeMath")
        tick_thickness.operation = "DIVIDE"
        tick_thickness.location = (-500, -700)
        tick_thickness.label = "tick thickness scaled down"
        links.new(group_input.outputs.get("thickness"), tick_thickness.inputs[0])
        tick_thickness.inputs[1].default_value = 100

        cubes = []
        for axix, _ in enumerate("XYZ"):
            comb = node_group.nodes.new("ShaderNodeCombineXYZ")
            comb.location = (-200, -300 - 200 * axix)
            for i in range(3):
                links.new(tick_thickness.outputs[0], comb.inputs[i])
            links.new(tick_size.outputs[0], comb.inputs[axix])
            cube = node_group.nodes.new("GeometryNodeMeshCube")
            cube.location = (0, -300 - 200 * axix)
            links.new(comb.outputs[0], cube.inputs[0])
            cubes.append(cube)

        join_tick = node_group.nodes.new("GeometryNodeJoinGeometry")
        join_tick.location = (300, -500)
        for cube in reversed(cubes):
            links.new(cube.outputs[0], join_tick.inputs[0])

        interface.new_socket("Geometry", in_out="OUTPUT", socket_type='NodeSocketGeometry')
        interface.items_tree[-1].attribute_domain = 'POINT'
        group_output = node_group.nodes.new("NodeGroupOutput")
        group_output.location = (500, -200)
        links.new(join_tick.outputs[0], group_output.inputs[0])
