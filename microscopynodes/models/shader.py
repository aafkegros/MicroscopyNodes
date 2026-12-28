"""Detached shader configurations and normalized contrast curves."""
from dataclasses import dataclass

from cmap import Color, Colormap

from .types import AlphaMode, ColormapLike, Contrast


# subtractive space as derived from https://trygvrad.github.io/multivariate-colormaps-for-n-dimensions/ (not a true implementation)
INIT_COLORS = [
    Color("#008AE4"),
    Color("#4A5B00"),
    Color("#A12352"),
    Color("#D55800"),
    Color("#9061D9"),
    Color("#006C4D"),
    Color("#CF458F"),
    Color("#0093AF"),
]


def default_colormap(ix: int) -> Colormap:
    """Choose a native color by channel position, independent of file and shader slots."""
    return Colormap([INIT_COLORS[ix % len(INIT_COLORS)]])


def contrast_stops(limits: Contrast) -> list[tuple[float, float]]:
    """Expand a range and check Blender ramp capacity and normalized coordinates."""
    stops = limits if isinstance(limits, list) else [(limits[0], 0.), (limits[1], 1.)]
    if (not 2 <= len(stops) <= 32 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in stops)
            or any(a[0] >= b[0] for a, b in zip(stops, stops[1:]))):
        raise ValueError("Use 2–32 increasing stops and values in [0, 1]")
    return stops


@dataclass
class VolumeShader:
    """Settings to apply to a volume branch. None leaves a control unchanged."""

    colormap: ColormapLike | Colormap | None = None
    contrast_limits: Contrast | None = None
    alpha_limits: tuple[float, float] | None = None
    opacity: float | None = None
    emission: bool | None = None
    alpha_mode: AlphaMode | None = None


@dataclass
class MeshShader:
    """Settings for a surface or label mask branch."""

    attribute: str | None = None
    colormap: ColormapLike | Colormap | None = None
    emission: bool | None = None
