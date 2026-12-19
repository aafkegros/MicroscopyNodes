"""Keep older group definitions in use by saved materials intact."""
from collections.abc import Callable

import bpy


def compatible_name(name: str, compatible: Callable[[bpy.types.ShaderNodeTree], bool]) -> str:
    """Reuse a compatible sibling or build alongside an incompatible legacy tree."""
    candidate = name
    suffix = 0
    while (tree := bpy.data.node_groups.get(candidate)) is not None:
        if tree.bl_idname == "ShaderNodeTree" and compatible(tree):
            return candidate
        suffix += 1
        candidate = f"{name}.{suffix:03d}"
    return candidate
