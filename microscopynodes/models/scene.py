"""Physical scale and placement configuration for the Blender scene."""
from typing import TYPE_CHECKING, Tuple

import numpy as np
from pydantic import BaseModel, Field, field_validator

from ..handle_blender_structs.units import output_scale_for_import_scale
from .types import ImportLocation


class SceneModel(BaseModel):
    """Scale and initial placement for imported datasets."""
    output_scale: float = Field(description="Meters represented by one Blender unit.")
    import_transform: Tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0), description="Anchor fractions along XYZ for initial holder placement.")

    if TYPE_CHECKING:
        # The before validators also accept presets. The stored fields are numeric.
        def __init__(self, *, output_scale: float | str,
                     import_transform: ImportLocation | tuple[float, float, float] = ...) -> None: ...

    def import_placement(self, input_scale: float, bbox: tuple[np.ndarray, np.ndarray, np.ndarray]) -> tuple[float, np.ndarray]:
        """Scale and origin offset before any user edits to the holder."""
        scale = float(input_scale) / self.output_scale
        # Origin preserves source coordinates. Center modes anchor the bounds.
        mins, _, extent = bbox
        offset = -np.asarray(self.import_transform) * extent if any(self.import_transform) else mins
        return scale, offset * scale

    @field_validator("output_scale", mode="before")
    def _parse_output_scale(cls, v):
        return cls.output_scale_value(v)

    @field_validator("import_transform", mode="before", json_schema_input_type=ImportLocation | tuple[float, float, float])
    def _parse_import_transform(cls, value):
        if isinstance(value, str):
            return {
                "ZERO": (0.0, 0.0, 0.0),
                "XY_CENTER": (0.5, 0.5, 0.0),
                "XYZ_CENTER": (0.5, 0.5, 0.5),
            }[value]
        return tuple(float(component) for component in value)

    @classmethod
    def output_scale_value(cls, value: str | float) -> float:
        """Resolve a scale preset or numeric scale to meters per Blender unit."""
        return output_scale_for_import_scale(value)
