"""Typed sockets for the existing nodebpy microscopy groups."""
from typing import NamedTuple

import bpy
from nodebpy.builder import FloatSocketGrid, GeometrySocket

from .min_nodes.geo_nodes.masking.nodeMaskGrid import MaskGrid as _MaskGrid
from .min_nodes.geo_nodes.measure.nodeProjectGridToMesh import ProjectGridToMesh as _ProjectGridToMesh


class _ImportOutputs(NamedTuple):
    grid: FloatSocketGrid
    volume: GeometrySocket


class ImportMicroscopyVolume:
    """Wrap an already configured Import Multiscale Grid instance."""
    def __init__(self, node: bpy.types.GeometryNodeGroup):
        self.node = node

    @property
    def o(self) -> _ImportOutputs:
        outputs = self.node.outputs
        return _ImportOutputs(FloatSocketGrid(outputs["Grid"]), GeometrySocket(outputs["Volume"]))


class _MaskOutputs(NamedTuple):
    inside_mask: FloatSocketGrid
    outside_mask: FloatSocketGrid


class MaskGrid(_MaskGrid):
    @property
    def o(self) -> _MaskOutputs:
        outputs = self.node.outputs
        return _MaskOutputs(FloatSocketGrid(outputs["Inside Mask"]), FloatSocketGrid(outputs["Outside Mask"]))


class _ProjectionOutputs(NamedTuple):
    mesh: GeometrySocket


class ProjectGridToMesh(_ProjectGridToMesh):
    @property
    def o(self) -> _ProjectionOutputs:
        return _ProjectionOutputs(GeometrySocket(self.node.outputs["Mesh"]))
