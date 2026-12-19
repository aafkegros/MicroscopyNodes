"""One-off sources use the same models and live graph as explicit imports."""
import bpy
import dask.array as da
import databpy as db
import numpy as np
import pytest
import tifffile

import microscopynodes as micn
from microscopynodes.blender_state import streams
from .test_dataset_state import sources


def test_source_file(sources):
    path = sources[0].parent / "channels.tif"
    tifffile.imwrite(path, np.arange(1536, dtype="u2").reshape(8, 3, 8, 8),
                     imagej=True, metadata={"axes": "ZCYX"})
    before = len(bpy.data.objects)
    source = micn.Source(path, channel=2, name="DNA")
    explicit = micn.SourceModel.from_file(str(path), channel=2, name="DNA")
    assert type(source) is micn.SourceModel
    assert source.name == explicit.name and source.data.ix == 2
    assert source.data.affine == explicit.data.affine
    assert len(bpy.data.objects) == before
    with pytest.raises(ValueError, match="No channel"):
        micn.Source(path, channel=3)
    with pytest.raises(TypeError, match="calibration"):
        micn.Source(path, pixel_size=2)


def test_source_array():
    data = da.arange(120, chunks=20).reshape(2, 3, 4, 5)
    source = micn.Source(data, axes_order="CZYX", channel=1, pixel_size=(1, 2, 3), unit="nm")
    assert source.data._source_array is data
    assert source.data.unit == pytest.approx(1e-9)
    np.testing.assert_array_equal(source.data.affine, np.diag([1, 2, 3, 1]))
    np.testing.assert_array_equal(source.data.data.compute(), data[1].compute())
    image = micn.Source(np.zeros((4, 5)), pixel_size=.25)
    assert image.data.axes_order == "yx"
    np.testing.assert_array_equal(image.data.affine, np.diag([.25, .25, 1, 1]))
    with pytest.raises(ValueError, match="axes_order"):
        micn.Source(data)
    with pytest.raises(ValueError, match="No channel"):
        micn.Source(data, axes_order="czyx", channel=2)
    with pytest.raises(ValueError, match="either"):
        micn.Source(data, axes_order="czyx", pixel_size=2, affine=np.eye(4))
    with pytest.raises(TypeError, match="resolution"):
        micn.Source(data, resolution=1)


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_inline_sources(sources, storage):
    ds = micn.Dataset("Mixed", cache_option=storage, cache_path=sources[0].parent)
    image = np.arange(512, dtype="f4").reshape(8, 8, 8)
    with ds.volume() as volume:
        filtered = volume.import_grid(micn.Source(image, name="Filtered"))
        raw = volume.import_grid(micn.Source(sources[0], name="Raw"))
        volume.add_channel("Processed", grid=filtered.o.grid, source=ds.sources["Filtered"])
        volume.add_channel("Original", grid=raw.o.grid)
    assert ds.volume.bundle["Processed"].source is ds.sources["Filtered"]
    assert ds.sources["Filtered"].data.axes_order == "zyx"
    assert ds.sources["Raw"].data.source == str(sources[0])
    if storage == "IN_RAM":
        stream = streams.stream_for_holder(ds.holder.object)
        assert len(stream.channels) == 2
        packed = db.named_attribute(ds.holder.object, "position").ravel()
        np.testing.assert_allclose(packed[:image.size], image.ravel() / image.max())


def test_inline_dask_frames(sources):
    image = np.arange(512, dtype="f4").reshape(8, 8, 8)
    data = da.from_array(np.stack([image, image[::-1]]), chunks=(1, 4, 4, 4))
    bpy.context.scene.frame_set(0)
    with micn.Dataset().volume() as volume:
        grid = volume.import_grid(micn.Source(data, axes_order="tzyx"))
        volume.add_channel("Signal", grid=grid.o.grid)
    bpy.context.scene.frame_set(1)
    packed = db.named_attribute(volume.dataset.holder.object, "position").ravel()
    np.testing.assert_allclose(packed[:image.size], image[::-1].ravel() / image.max())
