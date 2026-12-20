"""NumPy preparation for signed data, processed overlays and linear RGB."""
import numpy as np


def diverging(data: np.ndarray, *, data_range: tuple[float, float] | None = None,
              color_range: tuple[float, float] | None = None):
    """Return display data, physical range and contrast stops for a diverging LUT.

    Keep the raw array for measurements. Use unit_display_range on the loaded
    channel to preserve the display domain before applying the color ramp.
    """
    raw = np.asarray(data, dtype=np.float64)
    if not raw.size or not np.isfinite(raw).all():
        raise ValueError("Expected finite samples")
    lo, hi = data_range or (float(raw.min()), float(raw.max()))
    blue, red = color_range or (lo, hi)
    if not (np.isfinite([lo, hi]).all() and lo <= blue < 0 < red <= hi):
        raise ValueError("Color endpoints must straddle zero inside the data range")

    def position(value: float) -> float:
        return (value - lo) / (hi - lo)

    display = np.clip((raw - lo) / (hi - lo), 0, 1).astype("float32")
    stops = [(position(blue), 0.0), (position(0), 0.5), (position(red), 1.0)]
    return display, (lo, hi), stops


def raw_and_smoothed(image: np.ndarray) -> np.ndarray:
    """Optional scikit-image step, ZYX with voxel spacing 0.4, 0.1, 0.1 µm."""
    from skimage.filters import gaussian

    if image.ndim != 3:
        raise ValueError("Expected ZYX")
    smooth = gaussian(image, sigma=(0.5, 2, 2), preserve_range=True)
    return np.stack([image, smooth]).astype("float32")


def linear_rgb(image: np.ndarray, *, white: float, srgb: bool) -> np.ndarray:
    """Convert YXC or ZYXC to channel-first linear light with one white level."""
    if image.ndim not in (3, 4) or image.shape[-1] != 3 or not 0 < white < np.inf:
        raise ValueError("Expected RGB with a positive finite white level")
    values = np.asarray(image, dtype=np.float32) / white
    if not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
        raise ValueError("Samples outside the declared range")
    if srgb:
        values = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    return np.moveaxis(values, -1, 0)


if __name__ == "__main__":
    display, bounds, stops = diverging(
        np.array([-2, 0, 6]), data_range=(-2, 6), color_range=(-1, 3),
    )
    np.testing.assert_allclose(display, [0, 0.25, 1])
    assert stops == [(0.125, 0.0), (0.25, 0.5), (0.625, 1.0)]
    rgb = linear_rgb(np.array([[[255, 64, 0]]]), white=255, srgb=False)
    np.testing.assert_allclose(rgb[:, 0, 0], [1, 64 / 255, 0])


def unit_display_range(channel):
    """Keep a static float image prepared in [0, 1] on a common display scale.

    Apply after loading each source, and again after data reload. The importer
    divided these values by the source peak before building its grid.
    """
    inputs = channel.import_node.inputs
    peak = inputs["Original Maximum"].default_value
    if not 0.0001 <= peak <= 1:
        raise ValueError("Expected a static unit image with a representable reciprocal peak")
    inputs["VDB Minimum"].default_value = 0.
    inputs["VDB Maximum"].default_value = 1. / peak
    inputs["Normalized"].default_value = True
