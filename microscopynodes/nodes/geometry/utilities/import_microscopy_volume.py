from typing import TYPE_CHECKING, Literal, Self

from nodebpy import geometry as g
from nodebpy.builder import (
    BooleanSocket, CustomGeometryGroup, FloatSocket, FloatSocketGrid, GeometrySocket,
    IntegerSocket, MatrixSocket, MenuSocket, ObjectSocket, SocketAccessor, StringSocket,
    VectorSocket,
)
from nodebpy.types import (
    InputBoolean,
    InputFloat,
    InputInteger,
    InputMatrix,
    InputVector,
    InputObject,
    InputString,
)

from ..._menus import MenuLink
from ....models.types import CacheOption, FilePath, Resolution
from .. import affine
from ._import_access import ImportSettings, _ImportAccess, applied_settings, is_ram
from .packed_volume import PackedVolume
from .holder_bundle_inputs import HolderBundleInputs


class ImportMicroscopyVolume(CustomGeometryGroup, _ImportAccess):
    """Read a grid from VDB files or packed RAM data and apply its channel transform."""

    _name = "Import Microscopy Volume"

    @property
    def is_ram(self) -> bool:
        """Whether this binding uses packed RAM samples, including saved offline samples."""
        return is_ram(self.node)

    @property
    def applied_settings(self) -> ImportSettings:
        """Read path, channel, resolution, cache_option and cache_path from the live binding."""
        return applied_settings(self.node)

    @property
    def requested_settings(self) -> ImportSettings:
        """Read the editor controls. Ordinary groups only have applied settings."""
        settings = getattr(self.node, "requested_settings", None)
        return settings if settings is not None else self.applied_settings

    @property
    def cache_option(self) -> CacheOption | None:
        """Applied storage, or None if a legacy group has no identifiable cache location."""
        return self.applied_settings.cache_option

    @property
    def cache_path(self) -> str | None:
        """Custom cache root for PATH storage, otherwise None."""
        return self.applied_settings.cache_path

    @property
    def resolution(self) -> Resolution:
        """Applied zero-based level or `"dynamic"` for adaptive RAM sampling."""
        return self.applied_settings.resolution

    def apply_settings(self) -> Self:
        """Apply pending node edits synchronously, including any required file export.

        Returns this wrapper. Unchanged settings leave the current binding in place.
        """
        from ....blender_state.import_pipeline import run_import
        from ....blender_state.node_updates import settings_request

        if self.requested_settings != self.applied_settings:
            run_import(settings_request(self.node))
        return self

    def update_storage(
        self, *, cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
        resolution: Resolution | Literal["current"] | None = "current",
    ) -> Self:
        """Rebind one managed import in place, keeping downstream links and calibration.

        Omit a setting to keep it. For RAM, `None` and `"dynamic"` select adaptive
        sampling. Moving a dynamic import to files uses its reference level unless
        a specific level is supplied. PATH needs an existing cache directory.
        """
        from ....blender_state.node_updates import update_storage
        update_storage(self.node, cache_option, cache_path, resolution)
        return self

    def _group_name(self) -> str:
        return affine.group_name(self._name)

    class _Inputs(SocketAccessor):
        source: MenuSocket
        scale_mode: MenuSocket
        holder: ObjectSocket
        grid_name: StringSocket
        normalized: BooleanSocket
        vdb_minimum: FloatSocket
        vdb_maximum: FloatSocket
        original_maximum: FloatSocket
        include: BooleanSocket
        template_str: StringSocket
        cache_dir: StringSocket
        dataset_hash: StringSocket
        scale: IntegerSocket
        masked: StringSocket
        channel_ix: IntegerSocket
        original_path: StringSocket
        channel_affine_matrix: MatrixSocket
        vertex_offset: IntegerSocket
        size_x: IntegerSocket
        size_y: IntegerSocket
        size_z: IntegerSocket
        grid_origin: VectorSocket
        voxel_size: VectorSocket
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
        volume: GeometrySocket
        grid: FloatSocketGrid

    if TYPE_CHECKING:
        @property
        def i(self) -> _Inputs: ...

        @property
        def o(self) -> _Outputs: ...

    def __init__(
        self,
        holder: InputObject = None,
        grid_name: InputString = "data",
        normalized: InputBoolean = True,
        vdb_minimum: InputFloat = 0.0,
        vdb_maximum: InputFloat = 1.0,
        original_maximum: InputFloat = 1.0,
        include: InputBoolean = False,
        template_str: InputString = "",
        cache_dir: InputString = "",
        dataset_hash: InputString = "",
        scale: InputInteger = 0,
        masked: InputString = "False",
        channel_ix: InputInteger = 0,
        original_path: InputString = "",
        channel_affine_matrix: InputMatrix = None,
        source: Literal["VDB", "In RAM"] | MenuLink = "VDB",
        scale_mode: Literal["Static Scale", "Multiscale"] | MenuLink = "Static Scale",
        vertex_offset: InputInteger = 0,
        size_x: InputInteger = 1,
        size_y: InputInteger = 1,
        size_z: InputInteger = 1,
        grid_origin: InputVector = (0., 0., 0.),
        voxel_size: InputVector = (1., 1., 1.),
    ):
        super().__init__(
            Holder=holder,
            Source=source,

            **{
                "Scale Mode": scale_mode,
                "Vertex Offset": vertex_offset,
                "Size X": size_x,
                "Size Y": size_y,
                "Size Z": size_z,
                "Grid Origin": grid_origin,
                "Voxel Size": voxel_size,
                "Grid Name": grid_name,
                "Normalized": normalized,
                "VDB Minimum": vdb_minimum,
                "VDB Maximum": vdb_maximum,
                "Original Maximum": original_maximum,
                "Include": include,
                "template_str": template_str,
                "cache_dir": cache_dir,
                "dataset_hash": dataset_hash,
                "scale": scale,
                "masked": masked,
                "channel_ix": channel_ix,
                "original_path": original_path,
                "Channel Affine Matrix": channel_affine_matrix,
            },
        )

    def _build_group(self, tree):
        tree._arrange = "simple"

        tree.tree.is_modifier = True
        tree.tree.show_modifier_manage_panel = True

        source = tree.inputs.menu("Source", default_value="VDB")
        mode = tree.inputs.menu("Scale Mode", default_value="Static Scale")
        # The menu defines the socket choices. The stream reads this setting
        # before scheduling Dask work, outside Geometry Nodes evaluation.
        selector = g.MenuSwitch.boolean(menu=mode, items={"Static Scale": False, "Multiscale": True})
        selector.node.label = "Scale mode for the RAM reader"
        holder = tree.inputs.object("Holder")
        grid_name = tree.inputs.string("Grid Name", default_value="data")
        normalized = tree.inputs.boolean("Normalized", default_value=True)
        vdb_minimum = tree.inputs.float(
            "VDB Minimum",
            min_value=-10000.0,
            max_value=10000.0,
        )
        vdb_maximum = tree.inputs.float(
            "VDB Maximum",
            default_value=1.0,
            min_value=-10000.0,
            max_value=10000.0,
        )
        original_maximum = tree.inputs.float("Original Maximum", default_value=1.0)
        include = tree.inputs.boolean("Include")
        template_str = tree.inputs.string("template_str")
        cache_dir = tree.inputs.string("cache_dir")
        dataset_hash = tree.inputs.string("dataset_hash")
        scale = tree.inputs.integer("scale")
        masked = tree.inputs.string("masked", default_value="False")
        channel_ix = tree.inputs.integer("channel_ix")
        tree.inputs.string("original_path")
        channel_affine_matrix = tree.inputs.matrix("Channel Affine Matrix")

        vertex_offset = tree.inputs.integer("Vertex Offset", 0, min_value=0)
        size = [tree.inputs.integer("Size " + axis, 1, min_value=1) for axis in "XYZ"]
        origin = tree.inputs.vector("Grid Origin", default_value=(0., 0., 0.))
        step = tree.inputs.vector("Voxel Size", default_value=(1., 1., 1.))

        volume_output = tree.outputs.geometry("Volume")
        grid_output = tree.outputs.float("Grid", structure_type="GRID")

        channel_affine_matrix = affine.build(tree, channel_affine_matrix)

        frame = HolderBundleInputs(holder=holder).o.frame
        path = g.FormatString(
            format=template_str,
            items={
                "cache_dir": cache_dir,
                "dataset_hash": dataset_hash,
                "scale": scale,
                "masked": masked,
                "channel_ix": channel_ix,
                "t": frame,
            },
        ).o.string
        # Switch before reading the grid so the unused source stays unevaluated.
        in_ram = g.MenuSwitch.boolean(menu=source, items={"VDB": False, "In RAM": True}).o.output
        unpacked = PackedVolume(holder, vertex_offset, size, grid_name).o.volume
        local = g.CombineTransform(translation=origin, scale=step).o.transform
        imported_volume = g.Switch.geometry(
            switch=in_ram, false=g.ImportVDB(path=path).o.volume, true=unpacked,
        ).o.output
        transform = g.Switch.matrix(
            switch=in_ram, false=channel_affine_matrix,
            true=g.MultiplyMatrices(channel_affine_matrix, local).o.matrix,
        ).o.output

        source_grid = g.GetNamedGrid.float(
            volume=imported_volume,
            name=grid_name,
            remove=True,
        )
        ranged_grid = g.MapRange(
            value=source_grid.o.grid,
            from_min=vdb_minimum,
            from_max=vdb_maximum,
            to_min=0.0,
            to_max=1.0,
            clamp=True,
        ).o.result
        original_grid = g.Math.multiply(
            value=ranged_grid,
            value_001=original_maximum,
        ).o.value

        # Keep the normalized upper bound strictly below 1 so peak voxels are not
        # clipped when the Alpha Limits ramp's upper handle is at 1.0.
        normalized_grid = g.MapRange(
            value=source_grid.o.grid,
            from_min=vdb_minimum,
            from_max=vdb_maximum,
            to_min=0.0,
            to_max=0.9999,
            clamp=True,
        ).o.result

        normalized_volume = g.StoreNamedGrid.float(
            volume=imported_volume,
            name=grid_name,
            grid=normalized_grid,
        ).o.volume
        original_volume = g.StoreNamedGrid.float(
            volume=imported_volume,
            name=grid_name,
            grid=original_grid,
        ).o.volume
        selected_volume = g.Switch.geometry(
            switch=normalized,
            false=original_volume,
            true=normalized_volume,
        ).o.output

        output_grid = g.GetNamedGrid.float(
            volume=selected_volume,
            name=grid_name,
            remove=False,
        )
        transformed_grid = g.SetGridTransform.float(
            grid=output_grid.o.grid,
            transform=transform,
        ).o.grid

        fake_topology = g.CubeGridTopology(
            bounds_min=(-1.0, -1.0, -1.0),
            bounds_max=(1.0, 1.0, 1.0),
            resolution_x=3,
            resolution_y=3,
            resolution_z=3,
        ).o.topology
        fake_grid = g.FieldToGrid.float(
            topology=fake_topology,
            items={"Grid": 0.0},
        ).node.outputs["Grid"]
        fake_transform = g.CombineMatrix(
            column_1_row_1=1e-3,
            column_2_row_2=1e-3,
            column_3_row_3=1e-3,
            column_4_row_1=1_000_000.0,
            column_4_row_2=1_000_000.0,
            column_4_row_3=1_000_000.0,
        ).o.matrix
        invalid_grid = g.SetGridTransform.float(
            grid=fake_grid,
            transform=fake_transform,
        ).o.grid
        selected_grid = g.Switch.float(
            switch=include,
            false=invalid_grid,
            true=transformed_grid,
        ).o.output
        output_volume = g.StoreNamedGrid.float(
            volume=output_grid.o.volume,
            name=grid_name,
            grid=selected_grid,
        ).o.volume

        output_volume >> volume_output
        selected_grid >> grid_output
