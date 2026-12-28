"""Shared input types for public constructors, node imports and visual settings."""
from collections.abc import Sequence
from os import PathLike
from typing import Literal

import cmap
from dask import array as da
import numpy as np

FileCacheOption = Literal["TEMPORARY", "PATH", "WITH_PROJECT"]
CacheOption = Literal["IN_RAM", FileCacheOption]
Resolution = int | Literal["dynamic"]
FilePath = str | PathLike[str]
Image = np.ndarray | da.Array
PixelSize = float | tuple[float, float] | tuple[float, float, float]
Affine = Sequence[Sequence[float]] | np.ndarray
# Keep cmap's type-only forward references lazy for runtime get_type_hints().
type ColormapLike = cmap.ColormapLike
Contrast = tuple[float, float] | list[tuple[float, float]]
AlphaMode = Literal["Linear Alpha", "Constant Alpha"]
ImportLocation = Literal["ZERO", "XY_CENTER", "XYZ_CENTER"]
ImportScale = Literal[
    "AUTO_SCALE", "NANOMETER_SCALE", "NANOMETER_DECIMETER_SCALE",
    "NANOMETER_CENTIMETER_SCALE", "MICROMETER_SCALE",
    "MICROMETER_DECIMETER_SCALE", "MICROMETER_CENTIMETER_SCALE",
    "MILLIMETER_SCALE", "MILLIMETER_DECIMETER_SCALE",
    "MILLIMETER_CENTIMETER_SCALE", "METER_SCALE",
    "METER_DECIMETER_SCALE", "METER_CENTIMETER_SCALE",
]
