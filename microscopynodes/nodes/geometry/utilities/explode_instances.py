from typing import TYPE_CHECKING, Literal

from nodebpy import geometry as g
from nodebpy.builder import (
    CustomGeometryGroup, FloatSocket, GeometrySocket, MenuSocket, ObjectSocket, SocketAccessor,
)
from nodebpy.types import InputFloat, InputGeometry, InputObject

from ..._menus import MenuLink


class ExplodeInstances(CustomGeometryGroup):
    """Spread instances away from a chosen origin."""

    _name = "Explode Instances"

    class _Inputs(SocketAccessor):
        instances: GeometrySocket
        amount: FloatSocket
        origin: MenuSocket
        origin_object: ObjectSocket

    class _Outputs(SocketAccessor):
        instances: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        instances: InputGeometry = None,
        amount: InputFloat = None,
        origin: Literal["Centroid", "Object"] | MenuLink = "Centroid",
        origin_object: InputObject = None,
    ):
        super().__init__(
            Instances=instances,
            Amount=amount,
            Origin=origin,
            **{"Origin Object": origin_object},
        )

    def _build_group(self, tree):
        tree._arrange = "simple"
        tree.tree.description = "Move instances away from a shared origin"

        instances = tree.inputs.geometry(
            "Instances",
            "Instance geometry to spread apart",
        )
        amount = tree.inputs.float(
            "Amount",
            description="Distance to move each instance away from the instance center",
            subtype="DISTANCE",
        )
        origin = tree.inputs.menu(
            "Origin",
            default_value="Centroid",
            description="Point that instances move away from",
            optional_label=True,
        )
        origin_object = tree.inputs.object(
            "Origin Object",
            description="Object or empty used as the explosion origin",
            optional_label=True,
        )
        output = tree.outputs.geometry("Instances", description="Exploded instances")

        instance_bounds = g.InstanceBounds(use_radius=False)
        instance_position = (instance_bounds.o.min + instance_bounds.o.max) * 0.5
        centroid = g.AttributeStatistic.point.vector(
            geometry=g.RealizeInstances(geometry=instances).o.geometry,
            attribute=g.Position().o.position,
        ).o.mean
        center = g.MenuSwitch.vector(
            menu=origin,
            items={
                "Centroid": centroid,
                "Object": g.ObjectInfo(object=origin_object).o.location,
            },
        ).o.output
        direction = g.VectorMath.normalize(
            vector=instance_position - center,
        ).o.vector
        offset = g.VectorMath.scale(vector=direction, scale=amount).o.vector

        g.TranslateInstances(
            instances=instances,
            translation=offset,
            local_space=False,
        ).o.instances >> output
