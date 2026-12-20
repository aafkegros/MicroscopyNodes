"""Microscopy groups, shader paths and histograms for nodebpy material trees."""
from .add_shaders import AddShaders
from .element_wise_compare import ElementWiseCompare
from .filter_geometry_by_attribute import FilterGeometryByAttribute
from .ignore_extremes import IgnoreExtremes
from .microscopy_shading import MicroscopyShading
from .normalize_luminance import NormalizeLuminance
from .remap_object_id import RemapObjectID
from .slice_cube import SliceCube
from .volume_alpha import VolumeAlpha
from .histogram import draw_histogram, set_histogram
from .paths import MeshShaderNodes, VolumeShaderNodes, mesh_shader, volume_shader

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
    "MeshShaderNodes",
    "VolumeShaderNodes",
    "draw_histogram",
    "set_histogram",
    "mesh_shader",
    "volume_shader",
]
