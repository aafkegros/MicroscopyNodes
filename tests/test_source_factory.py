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
    assert source.name == explicit.name and source.ix == 2
    assert source.affine == explicit.affine
    assert len(bpy.data.objects) == before
    with pytest.raises(ValueError, match="No channel"):
        micn.Source(path, channel=3)
    with pytest.raises(TypeError, match="calibration"):
        micn.Source(path, pixel_size=2)


def test_source_array():
    data = da.arange(120, chunks=20).reshape(2, 3, 4, 5)
    source = micn.Source(data, axes_order="CZYX", channel=1, pixel_size=(1, 2, 3), unit="nm")
    assert source._source_array is data
    assert source.unit == pytest.approx(1e-9)
    np.testing.assert_array_equal(source.affine, np.diag([1, 2, 3, 1]))
    np.testing.assert_array_equal(source.data.compute(), data[1].compute())
    image = micn.Source(np.zeros((4, 5)), pixel_size=.25)
    assert image.axes_order == "yx"
    np.testing.assert_array_equal(image.affine, np.diag([.25, .25, 1, 1]))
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
        source = micn.Source(image, name="Filtered")
        filtered = volume.import_grid(source)
        raw = volume.import_grid(micn.Source(sources[0], name="Raw"))
        volume.add_channel("Processed", grid=filtered.o.grid)
        volume.add_channel("Original", grid=raw.o.grid)
    assert ds.volume.bundle["Processed"].source.node == ds.volume.sources["Filtered"].node
    assert ds.volume.sources["Filtered"].channel_index == 0
    assert ds.volume.sources["Raw"].path == str(sources[0])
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


def test_sources_view_tracks_recipes_without_storing_display_settings():
    data = np.ones((4, 4, 4))
    a, b = [micn.Source(data, name="Raw") for _ in range(2)]
    model = micn.DatasetModel(channels=[a, micn.ChannelModel(source=b, viz=micn.ChannelVizModel(surface=True))])
    view = model.sources
    assert list(view) == ["Raw", "Raw_001"]
    assert view["Raw"] is a and view["Raw_001"] is b
    assert model.channels[1].viz.cmap == micn.ChannelVizModel(ix=1).cmap
    assert not hasattr(a, "viz") and not hasattr(a, "generated")
    model.channels[0].viz.name = "Display"
    assert view["Raw"] is a
    model.channels.pop(0)
    assert list(view) == ["Raw"] and view["Raw"] is b
    b.name = "Edited"
    assert list(view) == ["Edited"]
    with pytest.raises(TypeError):
        view["Edited"] = a


def test_separate_source_and_channel_names_and_palette(sources):
    ds = micn.Dataset()
    raw = micn.Source(sources[0], name="Raw")
    viz = micn.ChannelVizModel(name="DNA", surface=True, emission=False)
    added = ds.add_channel(raw, viz=viz)
    assert added.node == ds.volume.sources["Raw"].node
    assert ds.surface.bundle["DNA"].source.path == ds.volume.bundle["DNA"].source.path == added.path
    assert not ds.volume.bundle["DNA"].shader.emission
    reader, = streams.stream_for_holder(ds.holder.object).channels
    assert not hasattr(reader.channel, "viz")
    assert set(reader.channel.products) == {"grid"}
    assert ds.surface.sources["Raw"].node != added.node
    ds.add_channel(micn.Source(sources[1], name="Signal"), viz=micn.ChannelVizModel(opacity=.4))
    assert ds.volume.bundle["Signal"].shader.opacity == pytest.approx(.4)
    for i, channel in enumerate(ds.volume.bundle.values()):
        np.testing.assert_allclose(channel.shader.colormap.lut(2), micn.ChannelVizModel(ix=i).cmap.lut(2), atol=1e-5)


def test_published_index_sets_color_after_shader_rewire(sources):
    ds = micn.Dataset()
    source = micn.Source(np.ones((3, 4, 4, 4)), axes_order="czyx", channel=2)
    with ds.volume() as volume:
        grid = volume.import_grid(source).o.grid
        a = volume.add_channel("A", grid=grid)
        tree = a.shader.node_tree
        inputs = tree.nodes["Add Shaders"].inputs
        link = inputs[0].links[0]
        output = link.from_socket
        tree.links.remove(link)
        tree.links.new(output, inputs[-1])
        b = volume.add_channel("B", grid=grid)
    assert b.shader.slot == 0
    for i, channel in enumerate([a, b]):
        np.testing.assert_allclose(channel.shader.colormap.lut(2), micn.ChannelVizModel(ix=i).cmap.lut(2), atol=1e-5)
