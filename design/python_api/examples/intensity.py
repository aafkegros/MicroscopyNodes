"""Map signed data onto a diverging palette, with zero at the neutral color."""
import numpy as np

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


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


def unit_display_range(channel):
    """Keep a static float image prepared in [0, 1] on a common display scale.

    Apply after loading each source, and again after data reload. The importer
    divided these values by the source peak before building its grid.
    """
    inputs = channel.import_node.i
    peak = inputs.original_maximum.socket.default_value
    if not 0.0001 <= peak <= 1:
        raise ValueError("Expected a static unit image with a representable reciprocal peak")
    inputs.vdb_minimum.socket.default_value = 0.
    inputs.vdb_maximum.socket.default_value = 1. / peak
    inputs.normalized.socket.default_value = True


if __name__ == "__main__":
    z, y, x = np.ogrid[-10:11, -32:33, -32:33]
    raw = x * np.exp(-(x**2 + y**2 + (2*z)**2) / 200)
    display, bounds, stops = diverging(raw, color_range=(-3., 3.))
    ds = micn.add_image(display, colormap="matplotlib:coolwarm",
                        contrast_limits=[(x * .9999, y) for x, y in stops])
    channel = next(iter(ds.volume.channels.values()))
    unit_display_range(channel)
    print("Physical range", bounds)
