"""Operations on a single Blender import instance shared by both nodebpy groups."""
from typing import Self, TYPE_CHECKING

import bpy
import numpy as np

from ... import geometry
from ....data_model import Affine
if TYPE_CHECKING:
    from .... import SourceModel
else:
    from ....data_model import SourceModel


class _ImportAccess:
    node: bpy.types.GeometryNodeGroup

    @property
    def affine(self) -> np.ndarray:
        """Read a copy of the absolute XYZ transform in physical dataset units."""
        from ..affine import absolute
        return absolute(self.node)

    @property
    def path(self) -> str:
        """Original file path or in-session array URI stored on this instance."""
        return self.node.inputs["original_path"].default_value

    @property
    def channel_index(self) -> int:
        """Zero-based channel index within the original data."""
        return self.node.inputs["channel_ix"].default_value

    def update_source(
        self, source: "SourceModel | geometry.ImportMicroscopyVolume | geometry.ImportMicroscopyMeshes",
    ) -> Self:
        """Rebind this instance and return it. Other imports keep their current data."""
        from ....blender_state.node_updates import update_source
        update_source(self.node, source)
        return self

    def update_affine(self, affine: Affine) -> None:
        """Set the shared source's absolute XYZ transform in dataset units."""
        from ....blender_state.node_updates import update_affine
        update_affine(self.node, affine)
