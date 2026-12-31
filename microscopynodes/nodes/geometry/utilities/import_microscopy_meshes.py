from typing import TYPE_CHECKING

from nodebpy import geometry as g
from nodebpy.builder import (
    BooleanSocket, CustomGeometryGroup, FloatSocket, GeometrySocket, IntegerSocket, MatrixSocket,
    MenuSocket, ObjectSocket, SocketAccessor, StringSocket, VectorSocket,
)
from nodebpy.types import (
    InputBoolean,
    InputInteger,
    InputMatrix,
    InputObject,
    InputString,
)

from .. import affine
from ._import_access import _ImportAccess
from .packed_volume import packed_geometry
from .holder_bundle_inputs import HolderBundleInputs


class ImportMicroscopyMeshes(CustomGeometryGroup, _ImportAccess):
    """Read label instances from cached files or a streamed mesh."""

    _name = "Import Labelmask"

    def _group_name(self) -> str:
        import bpy
        name = affine.group_name(self._name)
        existing = bpy.data.node_groups.get(name)
        if existing and "Mesh Slot" not in existing.interface.items_tree:
            return name + " (Packed)"
        return name

    class _Inputs(SocketAccessor):
        source: MenuSocket
        scale_mode: MenuSocket
        mesh_slot: IntegerSocket
        grid_origin: VectorSocket
        voxel_size: VectorSocket
        mesher: StringSocket
        holder: ObjectSocket
        include: BooleanSocket
        template_str: StringSocket
        cache_dir: StringSocket
        dataset_hash: StringSocket
        scale: IntegerSocket
        resolution: IntegerSocket
        channel_ix: IntegerSocket
        original_path: StringSocket
        channel_affine_matrix: MatrixSocket
        affine_xx: FloatSocket
        affine_xy: FloatSocket
        affine_xz: FloatSocket
        affine_xt: FloatSocket
        affine_yx: FloatSocket
        affine_yy: FloatSocket
        affine_yz: FloatSocket
        affine_yt: FloatSocket
        affine_zx: FloatSocket
        affine_zy: FloatSocket
        affine_zz: FloatSocket
        affine_zt: FloatSocket

    class _Outputs(SocketAccessor):
        geometry: GeometrySocket

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        holder: InputObject = None,
        include: InputBoolean = False,
        template_str: InputString = "",
        cache_dir: InputString = "",
        dataset_hash: InputString = "",
        scale: InputInteger = 0,
        resolution: InputInteger = 0,
        channel_ix: InputInteger = 0,
        original_path: InputString = "",
        channel_affine_matrix: InputMatrix = None,
    ):
        super().__init__(
            Holder=holder,
            Include=include,
            **{
                "template_str": template_str,
                "cache_dir": cache_dir,
                "dataset_hash": dataset_hash,
                "scale": scale,
                "resolution": resolution,
                "channel_ix": channel_ix,
                "original_path": original_path,
                "Channel Affine Matrix": channel_affine_matrix,
            },
        )

    def _build_group(self, tree):
        tree._arrange = "simple"

        tree.tree.is_modifier = True
        tree.tree.show_modifier_manage_panel = True

        holder = tree.inputs.object("Holder")
        include = tree.inputs.boolean("Include")
        template_str = tree.inputs.string("template_str")
        cache_dir = tree.inputs.string("cache_dir")
        dataset_hash = tree.inputs.string("dataset_hash")
        scale = tree.inputs.integer("scale")
        resolution = tree.inputs.integer("resolution")
        channel_ix = tree.inputs.integer("channel_ix")
        tree.inputs.string("original_path")
        channel_affine_matrix = tree.inputs.matrix("Channel Affine Matrix")
        geometry_output = tree.outputs.geometry("Geometry")

        channel_affine_matrix = affine.build(tree, channel_affine_matrix)

        frame = HolderBundleInputs(holder=holder).o.frame
        path = g.FormatString(
            format=template_str,
            items={
                "cache_dir": cache_dir,
                "dataset_hash": dataset_hash,
                "scale": scale,
                "resolution": resolution,
                "channel_ix": channel_ix,
                "t": frame,
            },
        ).o.string
        obj_path = g.JoinStrings(strings=(path, ".obj"), delimiter="").o.string
        csv_path = g.JoinStrings(strings=(path, ".csv"), delimiter="").o.string

        imported_instances = g.ImportOBJ(path=obj_path).o.instances
        imported_ids = g.ImportCSV(path=csv_path, delimiter=",").o.point_cloud

        oid = g.SampleIndex.point.integer(
            geometry=imported_ids,
            value=g.NamedAttribute.integer(name="oid").o.attribute,
            index=g.Index().o.index,
            clamp=False,
        ).o.value
        geometry_with_oid = g.StoreNamedAttribute.instance.integer(
            geometry=imported_instances,
            name="oid",
            value=oid,
        ).o.geometry

        source = tree.inputs.menu("Source", default_value="Files")
        mode = tree.inputs.menu("Scale Mode", default_value="Static Scale")
        g.MenuSwitch.boolean(menu=mode, items={"Static Scale": False, "Multiscale": True})
        in_ram = g.MenuSwitch.boolean(menu=source, items={"Files": False, "In RAM": True}).o.output
        tree.inputs.string("Mesher", default_value="zmesh")
        slot = tree.inputs.integer("Mesh Slot", 0, min_value=0)
        origin = tree.inputs.vector("Grid Origin", (0., 0., 0.))
        step = tree.inputs.vector("Voxel Size", (1., 1., 1.))
        selection = g.Compare.integer.equal(g.NamedAttribute.integer(name="_MiN_label_slot").o.attribute, slot)
        local = g.SeparateGeometry.face(geometry=packed_geometry(holder), selection=selection.o.result).o.selection
        calibrated = g.TransformGeometry(geometry=local, translation=origin, scale=step).o.geometry
        split = g.SplitToInstances.face(
            geometry=calibrated, group_id=g.NamedAttribute.integer(name="oid").o.attribute,
        )
        instances = g.StoreNamedAttribute.instance.integer(
            geometry=split.o.instances, name="oid", value=split.o.group_id,
        ).o.geometry
        selected = g.Switch.geometry(switch=in_ram, true=instances, false=geometry_with_oid).o.output
        transformed = g.TransformGeometry(
            geometry=selected,
            mode="Matrix",
            transform=channel_affine_matrix,
        ).o.geometry
        g.Switch.geometry(
            switch=include,
            true=transformed,
        ).o.output >> geometry_output
