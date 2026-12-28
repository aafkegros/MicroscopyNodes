"""Typed microscopy node groups for nodebpy.

Use `geometry` in an object's Geometry Nodes tree and `shader` in a material
tree. Group instances expose input sockets through `.i`, output sockets
through `.o` and the underlying Blender node through `.node`.
"""
from nodebpy.builder import CustomGeometryGroup

from . import geometry, shader

__all__ = ["geometry", "shader"]


def __dir__() -> list[str]:
    return sorted(__all__)


# Include helper groups for lookup by Blender name, independently of menu visibility.
GEOMETRY_GROUPS = {
    cls._name: cls
    for cls in (getattr(geometry, name) for name in geometry.__all__)
    if isinstance(cls, type) and issubclass(cls, CustomGeometryGroup)
    and cls not in (geometry.ClipFieldToBox, geometry.PackedVolume)
}
SHADER_GROUPS = {
    cls._name: cls for cls in (
        shader.NormalizeLuminance, shader.MicroscopyShading,
        shader.FilterGeometryByAttribute, shader.SliceCube,
    )
}


def node_group(name):
    """Find or create a shared group definition by its Blender display name."""
    group = GEOMETRY_GROUPS.get(name) or SHADER_GROUPS.get(name)
    return group.create_group() if group is not None else None
