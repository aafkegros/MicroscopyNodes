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
    explicit = micn.SourceModel.from_file(str(path), channel=2, name="DNA")
    with micn.Dataset().volume() as volume:
        first = volume.import_grid(path, channel=2, name="DNA", resolution=0)
        second = volume.import_grid(explicit)
        third = volume.import_grid(explicit)
        with pytest.raises(ValueError, match="No channel"):
            volume.import_grid(path, channel=3)
        with pytest.raises(TypeError, match="calibration"):
            volume.import_grid(path, pixel_size=2)
        with pytest.raises(TypeError, match="SourceModel"):
            volume.import_grid(explicit, channel=0)
        for node in (first, first.node):
            with pytest.raises(TypeError, match="SourceModel"):
                volume.import_grid(node)
    assert list(volume.sources) == ["DNA", "DNA_001", "DNA_002"]
    assert len({first.node, second.node, third.node}) == 3
    for node in (first, second, third):
        assert node.path == str(path) and node.channel_index == 2
        np.testing.assert_array_equal(node.affine, explicit.affine)
    with volume.edit() as reopened:
        fourth = reopened.import_grid(path, channel=2, name="DNA")
    assert fourth.node == volume.sources["DNA_003"].node


def test_source_array(sources):
    data = da.arange(120, chunks=20, dtype="f4").reshape(2, 3, 4, 5)
    with micn.Dataset().volume() as volume:
        source = volume.import_grid(data, axes_order="CZYX", channel=1, pixel_size=(1, 2, 3), unit="nm")
        scaled = volume.import_grid(data, axes_order="czyx", scale=(3, 2, 1), translate=(6, 5, 4), unit="nm")
        with pytest.raises(ValueError, match="axes_order"):
            volume.import_grid(data)
        with pytest.raises(ValueError, match="No channel"):
            volume.import_grid(data, axes_order="czyx", channel=2)
        with pytest.raises(ValueError, match="either"):
            volume.import_grid(data, axes_order="czyx", pixel_size=2, affine=np.eye(4))
        with pytest.raises(ValueError, match="scale"):
            volume.import_grid(data, axes_order="czyx", pixel_size=2, scale=(1, 1, 1))
        with pytest.raises(TypeError, match="resolution"):
            volume.import_grid(data, resolution=1)
    assert source.channel_index == 1
    np.testing.assert_array_equal(source.affine, np.diag([1, 2, 3, 1]))
    np.testing.assert_array_equal(scaled.affine[:3, 3], [4, 5, 6])
    np.testing.assert_array_equal(scaled.affine[:3, :3], source.affine[:3, :3])


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_inline_sources(sources, storage):
    ds = micn.Dataset("Mixed", cache_option=storage, cache_path=sources[0].parent)
    image = np.arange(512, dtype="f4").reshape(8, 8, 8)
    with ds.volume() as volume:
        filtered = volume.import_grid(image, name="Filtered")
        raw = volume.import_grid(sources[0], name="Raw")
        volume.add_channel("Processed", grid=filtered.o.grid)
        volume.add_channel("Original", grid=raw.o.grid)
    assert ds.volume.channels["Processed"].import_node.node == ds.volume.sources["Filtered"].node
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
        grid = volume.import_grid(data, axes_order="tzyx")
        volume.add_channel("Signal", grid=grid.o.grid)
    bpy.context.scene.frame_set(1)
    packed = db.named_attribute(volume.dataset.holder.object, "position").ravel()
    np.testing.assert_allclose(packed[:image.size], image[::-1].ravel() / image.max())


def test_sources_view_tracks_recipes_without_storing_display_settings():
    data = np.ones((4, 4, 4))
    a, b = [micn.SourceModel.from_array(data, name="Raw") for _ in range(2)]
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
    raw = micn.SourceModel.from_file(sources[0], name="Raw")
    viz = micn.ChannelVizModel(name="DNA", surface=True, emission=False)
    added = ds.add_channel(raw, viz=viz)
    assert added.node == ds.volume.sources["Raw"].node
    assert ds.surface.channels["DNA"].import_node.path == ds.volume.channels["DNA"].import_node.path == added.path
    assert not ds.volume.channels["DNA"].shader.emission
    reader, = streams.stream_for_holder(ds.holder.object).channels
    assert not hasattr(reader.channel, "viz")
    assert set(reader.channel.products) == {"grid"}
    assert ds.surface.sources["Raw"].node != added.node
    ds.add_channel(micn.SourceModel.from_file(sources[1], name="Signal"), viz=micn.ChannelVizModel(opacity=.4))
    assert ds.volume.channels["Signal"].shader.opacity == pytest.approx(.4)
    for i, channel in enumerate(ds.volume.channels.values()):
        np.testing.assert_allclose(channel.shader.colormap.lut(2), micn.ChannelVizModel(ix=i).cmap.lut(2), atol=1e-5)


def test_published_index_sets_color_after_shader_rewire(sources):
    ds = micn.Dataset()
    source = micn.SourceModel.from_array(np.ones((3, 4, 4, 4)), axes_order="czyx", channel=2)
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
