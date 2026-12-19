"""Microscopy shader groups for use in nodebpy material trees."""
from .add_shaders import AddShaders
from .element_wise_compare import ElementWiseCompare
from .filter_geometry_by_attribute import FilterGeometryByAttribute
from .ignore_extremes import IgnoreExtremes
from .microscopy_shading import MicroscopyShading
from .normalize_luminance import NormalizeLuminance
from .remap_object_id import RemapObjectID
from .slice_cube import SliceCube
from .volume_alpha import VolumeAlpha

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
