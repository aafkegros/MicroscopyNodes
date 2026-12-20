"""Compare an image with its smoothed version. NumPy is sufficient by default."""
import numpy as np

USE_SKIMAGE = False  # Enable if scikit-image is available to Blender.

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn


def specimen() -> np.ndarray:
    z, y, x = np.ogrid[-8:9, -32:33, -32:33]
    radius_sq = (4 * z) ** 2 + y**2 + x**2
    nucleus = radius_sq <= 20**2
    signal = np.exp(-((4 * z) ** 2 + y**2 + (x - 18) ** 2) / 180)
    return np.stack([nucleus, signal]).astype("float32")


def raw_and_smoothed(image: np.ndarray) -> np.ndarray:
    """Process a ZYX volume with 0.4, 0.1, 0.1 µm spacing."""
    if image.ndim != 3:
        raise ValueError("Expected ZYX")
    if USE_SKIMAGE:
        from skimage.filters import gaussian
        smooth = gaussian(image, sigma=(.5, 2, 2), preserve_range=True)
    else:
        # Average a 5 × 5 neighborhood in each plane without wrapping the edges.
        padded = np.pad(image, ((0, 0), (2, 2), (2, 2)), mode="reflect")
        windows = np.lib.stride_tricks.sliding_window_view(padded, (5, 5), axis=(1, 2))
        smooth = windows.mean(axis=(-1, -2))
    return np.stack([image, smooth]).astype("float32")


if __name__ == "__main__":
    rng = np.random.default_rng(42)
    raw = rng.poisson(specimen()[1] * 8).astype("float32")
    ds = micn.add_image(raw_and_smoothed(raw), channel_axis=0, channel_names=["Raw", "Smoothed"],
                        scale=(.4, .1, .1), colormap=["cyan", "magenta"])
