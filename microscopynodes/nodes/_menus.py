"""Typed alternatives to the unrestricted string in nodebpy's InputMenu."""
from types import EllipsisType
from typing import Literal, Protocol

from nodebpy.builder import BaseNode, Socket
from nodebpy.types import Default


class _BlenderSocket(Protocol):
    # bpy.types.NodeSocket is Any without Blender stubs, which would allow every string.
    @property
    def is_output(self) -> bool: ...


MenuLink = BaseNode | Socket | _BlenderSocket | Default | EllipsisType | None
Sampling = Literal["Nearest Neighbor", "Trilinear", "Triquadratic"]
