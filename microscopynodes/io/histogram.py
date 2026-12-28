"""Volume normalization, histograms and display metadata for RAM and file imports."""
import numpy as np


NR_HIST_BINS = 2**16
HISTOGRAM_SAMPLE_SIZE = 65536


def get_leading_trailing_zero_float(arr):
    min_val = max(np.argmax(arr > 0) - 1, 0) / len(arr)
    max_val = min(len(arr) - (np.argmax(arr[::-1] > 0) - 1), len(arr)) / len(arr)
    return min_val, max_val


def lerp(left, right, amount):
    return left + (right - left) * amount


def volume_histogram(values, bounds):
    hist = np.histogram(values, bins=NR_HIST_BINS, range=bounds)[0]
    # Exclude the background bin for both unsigned and signed volumes.
    hist[0 if bounds[0] == 0 else NR_HIST_BINS // 2] = 0
    return hist


def normalize_volume(values, scale, *, sample=False):
    """Normalize in place. Keep the first nonzero peak across views and frames."""
    np.nan_to_num(values, copy=False, nan=0., posinf=0., neginf=0.)
    if scale is not None:
        values /= scale
        return scale, None

    low = float(values.min())
    high = float(values.max())
    scale = max(abs(low), abs(high)) or None
    if scale:
        values /= scale
    lower = -1. if low < 0 else 0.
    if sample and scale and values.size > HISTOGRAM_SAMPLE_SIZE:
        # Keep the true endpoints even for isolated bright voxels.
        flat = values.ravel(order="K")
        values = flat[np.linspace(0, flat.size - 1, HISTOGRAM_SAMPLE_SIZE, dtype=np.intp)]
        values[:2] = low / scale, high / scale
    hist = volume_histogram(values, (lower, 1.))
    metadata = volume_metadata(hist, lower, 1., scale or 1.)
    if not np.any(hist):
        # The shader curve needs a populated bin even for an empty view.
        metadata["histogram"][0] = values.size
    return scale, metadata


def volume_metadata(hist, hist_min, hist_max, data_max):
    if not np.any(hist):
        return {
            "range": (hist_min, hist_max),
            "vdb_min": hist_min,
            "vdb_max": hist_max,
            "zero": (0.0 - hist_min) / (hist_max - hist_min),
            "histogram": np.zeros(NR_HIST_BINS),
            "threshold": 0,
            "threshold_upper": 1.0,
            "data_max": data_max,
        }

    r0, r1 = get_leading_trailing_zero_float(hist)
    cropped = hist[int(r0 * NR_HIST_BINS): int(r1 * NR_HIST_BINS)]
    vdb_min = lerp(hist_min, hist_max, r0)
    vdb_max = lerp(hist_min, hist_max, r1)
    zero = (0.0 - vdb_min) / (vdb_max - vdb_min) if vdb_max != vdb_min else 0.0
    nonzero_bins = np.flatnonzero(cropped > 0)
    if len(nonzero_bins) ==1:
        return {
            "range": (vdb_min, vdb_max),
            "vdb_min": vdb_min,
            "vdb_max": vdb_max,
            "zero": zero,
            "histogram": cropped,
            "threshold": 0.01,
            "threshold_upper": 0.1,
            "data_max": data_max,
        }

    threshold = threshold_isodata(hist=cropped)

    cs = np.cumsum(cropped)
    threshold_upper = max(threshold + 2, np.searchsorted(cs, np.percentile(cs, 70)))

    if threshold < 30:
        threshold = 1
        threshold_upper = len(cropped)

    return {
        "range": (vdb_min, vdb_max),
        "vdb_min": vdb_min,
        "vdb_max": vdb_max,
        "zero": zero,
        "histogram": cropped,
        "threshold": threshold / len(cropped),
        "threshold_upper": threshold_upper / len(cropped),
        "data_max": data_max,
    }


def threshold_isodata(image=None, nbins=256, return_all=False, hist=None):
    if hist is None:
        hist, edges = np.histogram(image.ravel(), bins=nbins)
        bin_centers = (edges[:-1] + edges[1:]) / 2
    else:
        if isinstance(hist, tuple):
            hist, bin_centers = hist
        else:
            bin_centers = np.arange(len(hist))
    if len(bin_centers) == 1:
        return bin_centers if return_all else bin_centers[0]

    counts = hist.astype(float)
    csuml = np.cumsum(counts)
    csumh = csuml[-1] - csuml
    intensity_sum = counts * bin_centers
    csum_intensity = np.cumsum(intensity_sum)

    lower = np.divide(
        csum_intensity[:-1],
        csuml[:-1],
        out=np.full_like(csum_intensity[:-1], np.nan, dtype=float),
        where=csuml[:-1] != 0,
    )
    higher = np.divide(
        csum_intensity[-1] - csum_intensity[:-1],
        csumh[:-1],
        out=np.full_like(csumh[:-1], np.nan, dtype=float),
        where=csumh[:-1] != 0,
    )

    all_mean = (lower + higher) / 2.0
    bin_width = bin_centers[1] - bin_centers[0]
    distances = all_mean - bin_centers[:-1]
    valid = np.isfinite(distances)
    thresholds = bin_centers[:-1][valid & (distances >= 0) & (distances < bin_width)]

    if len(thresholds) == 0:
        return bin_centers if return_all else bin_centers[0]
    return thresholds if return_all else thresholds[0]
