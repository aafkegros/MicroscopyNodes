"""Typed outputs for the existing Microscopy Nodes geometry groups."""
from bpy.types import GeometryNodeGroup
from nodebpy.builder import FloatSocketGrid, GeometrySocket
from nodebpy.types import (
    InputBoolean, InputCollection, InputFloat, InputGeometry, InputInteger,
    InputMenu, InputObject, InputString,
)

class _ImportOutputs:
    grid: FloatSocketGrid
    volume: GeometrySocket

class ImportMicroscopyVolume:
    """Configured Import Multiscale Grid instance returned by import_grid()."""
    node: GeometryNodeGroup
    o: _ImportOutputs

class _MaskOutputs:
    inside_mask: FloatSocketGrid
    outside_mask: FloatSocketGrid

class MaskGrid:
    """Split a grid in the active geometry tree using the selected mask source."""
    node: GeometryNodeGroup
    o: _MaskOutputs
    def __init__(
        self, grid: InputFloat = 0.5, with_: InputMenu = "Object",
        object: InputObject = None, collection: InputCollection = None,
        mesh: InputGeometry = None, holder: InputObject = None,
        mask_resolution: InputFloat = 0.3, mask: InputFloat = 0.0,
    ) -> None: ...

class _ProjectionOutputs:
    mesh: GeometrySocket

class ProjectGridToMesh:
    """Average samples along normals and store the result on the returned mesh."""
    node: GeometryNodeGroup
    o: _ProjectionOutputs
    def __init__(
        self, grid: InputFloat = 0.0, mesh: InputGeometry = None,
        distance: InputFloat = 0.5, samples: InputInteger = 10,
        direction: InputMenu = "Both", name: InputString = "projected_val",
        mesh_parented_by_holder: InputBoolean = True, holder: InputObject = None,
    ) -> None: ...
