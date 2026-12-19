"""Microscopy shader groups for use in nodebpy material trees."""
from ...min_nodes.shader_nodes.nodeAddShaders import AddShaders
from ...min_nodes.shader_nodes.nodeElementWiseCompare import ElementWiseCompare
from ...min_nodes.shader_nodes.nodeFilterGeometryByAttribute import FilterGeometryByAttribute
from ...min_nodes.shader_nodes.nodeIgnoreExtremes import IgnoreExtremes
from ...min_nodes.shader_nodes.nodeMicroscopyShading import MicroscopyShading
from ...min_nodes.shader_nodes.nodeNormalizeLuminance import NormalizeLuminance
from ...min_nodes.shader_nodes.nodeRemapObjectID import RemapObjectID
from ...min_nodes.shader_nodes.nodeSliceCube import SliceCube
from ...min_nodes.shader_nodes.nodeVolumeAlpha import VolumeAlpha

__all__ = [
    "AddShaders",
    "ElementWiseCompare",
    "FilterGeometryByAttribute",
    "IgnoreExtremes",
    "MicroscopyShading",
    "NormalizeLuminance",
    "RemapObjectID",
    "SliceCube",
    "VolumeAlpha",
]
