import numpy as np
import pytest
import tifffile

from microscopynodes.file_to_array.sources import TifLoader


def test_tiff_reads_x_and_y_resolution_independently(tmp_path):
    path = tmp_path / "anisotropic.tif"
    tifffile.imwrite(path, np.zeros((8, 16), dtype=np.uint8), resolution=(4, 2))

    [dataset] = TifLoader().native_options(path)
    [channel] = dataset.channels

    assert np.diag(channel.data.affine_matrix)[:3] == pytest.approx([0.25, 0.5, 1.0])


def test_tiff_channels_share_one_lazy_array(tmp_path):
    path = tmp_path / "channels.TIFF"
    pixels = np.arange(2 * 8 * 16, dtype=np.uint16).reshape(2, 8, 16)
    tifffile.imwrite(path, pixels, photometric="minisblack", metadata={"axes": "CYX"})

    [dataset] = TifLoader().native_options(path)
    first, second = dataset.channels
    assert first.data._source_array is second.data._source_array
    np.testing.assert_array_equal(second.data.data.compute(), pixels[1])
