"""Process grids, meshes and annotations in the active Geometry Nodes tree.

Use `obj.import_grid()` or `obj.import_labelmask()` to bind a source during an
object edit. Pass output sockets to groups such as `MaskGrid` and
`ProjectGridToMesh`. Connect the result with `obj.add_channel()`.
"""
from .annotation.align_text_to_active_camera import AlignTextToActiveCamera
from .annotation.grid_verts import GridVerts
from .annotation.scale_grid import ScaleGrid
from .annotation.scale_bar_dynamic import ScaleBarDynamic
from .annotation.scale_bar_rigid import ScaleBarRigid
from .annotation.scale_box import ScaleBox
from .annotation.time_annotation import TimeAnnotation
from .combine_channels.iterate_over_grids import IterateOverGrids
from .combine_channels.iterate_over_meshes import IterateOverMeshes
from .combine_channels.iterate_over_subvolumes import IterateOverSubvolumes
from .combine_channels.join_microscopy_grids_and_meshes import JoinMicroscopyGridsAndMeshes
from .combine_channels.max_of_grids import MaxOfGrids
from .combine_channels.merge_subvolumes_to_grid import MergeSubvolumesToGrid
from .combine_channels.sum_of_grids import SumOfGrids
from .masking.clip_field_to_box import ClipFieldToBox
from .masking.mask_grid import MaskGrid
from .masking.mask_mesh import MaskMesh
from .masking.split_to_subvolumes import SplitToSubvolumes
from .measure.mesh_regionprops import MeshRegionprops
from .measure.project_grid_to_mesh import ProjectGridToMesh
from .measure.sample_grid_on_mesh import SampleGridOnMesh
from .annotation.crosshatch import Crosshatch
from .utilities.holder_bundle_inputs import HolderBundleInputs
from .process.custom_convolution import CustomConvolution
from .process.difference_of_box_blurs import DifferenceOfBoxBlurs
from .process.edge_blob_detection import EdgeBlobDetection
from .process.gradient_magnitude import GradientMagnitude
from .process.sharpen import Sharpen
from .utilities.import_microscopy_meshes import ImportMicroscopyMeshes
from .utilities.import_microscopy_volume import ImportMicroscopyVolume
from .utilities.active_grid_positions import ActiveGridPositions
from .utilities.explode_instances import ExplodeInstances
from .utilities.microscopy_grid_to_points import MicroscopyGridToPoints
from .utilities.packed_volume import PackedVolume

__all__ = [
    "ActiveGridPositions",
    "AlignTextToActiveCamera",
    "ClipFieldToBox",
    "Crosshatch",
    "CustomConvolution",
    "DifferenceOfBoxBlurs",
    "EdgeBlobDetection",
    "ExplodeInstances",
    "GradientMagnitude",
    "GridVerts",
    "HolderBundleInputs",
    "ImportMicroscopyMeshes",
    "ImportMicroscopyVolume",
    "IterateOverGrids",
    "IterateOverMeshes",
    "IterateOverSubvolumes",
    "JoinMicroscopyGridsAndMeshes",
    "MaskGrid",
    "MaskMesh",
    "MaxOfGrids",
    "MergeSubvolumesToGrid",
    "MeshRegionprops",
    "MicroscopyGridToPoints",
    "PackedVolume",
    "ProjectGridToMesh",
    "SampleGridOnMesh",
    "ScaleBarDynamic",
    "ScaleBarRigid",
    "ScaleBox",
    "ScaleGrid",
    "Sharpen",
    "SplitToSubvolumes",
    "SumOfGrids",
    "TimeAnnotation",
]


def __dir__() -> list[str]:
    return sorted(__all__)
