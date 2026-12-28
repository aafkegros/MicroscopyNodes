"""One-off sources use the same models and live graph as explicit imports."""
import bpy
import dask.array as da
import databpy as db
import numpy as np
import pytest
import tifffile

import microscopynodes as micn
from microscopynodes.streaming import handlers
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


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_replace_with_file_and_array(sources, tmp_path, storage):
    path = tmp_path / "replacement.tif"
    tifffile.imwrite(path, np.arange(1536, dtype="u2").reshape(8, 3, 8, 8),
                     imagej=True, metadata={"axes": "ZCYX"})
    ds = micn.Dataset()
    with ds.multichannel("Signals") as obj:
        raw = obj.import_grid(sources[0], name="DNA", cache_option=storage,
                              cache_path=tmp_path if storage == "PATH" else None, resolution=0)
        channel = obj.add_channel("Signal", grid=raw.o.grid)
    node = raw.node
    grid, frame = channel.grid.socket, channel.shader.frame
    rebound = micn.Dataset.from_holder(ds.holder.object).objects["Signals"].sources["DNA"]
    assert rebound.update_source(path, channel=2) is rebound
    assert raw.path == str(path) and raw.channel_index == 2
    assert raw.cache_option == storage and raw.resolution == 0
    assert raw.cache_path == (str(tmp_path) if storage == "PATH" else None)
    data = da.arange(120, chunks=20, dtype="f4").reshape(2, 3, 4, 5)
    raw.update_source(data, channel=1, axes_order="czyx", scale=(3, 2, 1), translate=(6, 5, 4))
    assert raw.channel_index == 1 and raw.resolution == 0
    np.testing.assert_allclose(raw.affine[:3, 3], [4, 5, 6])
    np.testing.assert_allclose(raw.affine.diagonal(), [1, 2, 3, 1])
    assert obj.sources["DNA"].node == node
    raw.update_source(np.ones((4, 4, 4)), pixel_size=2, name="Filtered")
    assert list(obj.sources) == ["Filtered"]
    assert channel.import_node.node == node and channel.grid.socket == grid
    assert channel.shader.frame == frame and list(obj.channels) == ["Signal"]
    np.testing.assert_allclose(raw.affine.diagonal(), [2, 2, 2, 1])
    before = raw.applied_settings
    with pytest.raises(TypeError, match="calibration"):
        raw.update_source(path, pixel_size=1)
    with pytest.raises(ValueError, match="No channel"):
        raw.update_source(path, channel=4)
    with pytest.raises(ValueError, match="scale"):
        raw.update_source(data, axes_order="czyx", pixel_size=1, scale=(1, 1, 1))
    assert raw.applied_settings == before and raw.node == node


def test_replacement_sampling_mode(sources):
    from .test_volume_sources import write_pyramid

    path = sources[0].with_suffix(".ims")
    write_pyramid(path)
    with micn.Dataset().volume() as volume:
        raw = volume.import_grid(path, resolution=1, name="Fixed")
    raw.update_source(path)
    assert raw.resolution == 1
    before = raw.applied_settings
    with pytest.raises(ValueError, match="resolution"):
        raw.update_source(sources[0])
    assert raw.applied_settings == before
    raw.update_source(path, resolution=None)
    assert raw.resolution == "dynamic"
    raw.update_source(path)
    assert raw.resolution == "dynamic"
    raw.update_source(path, resolution=0)
    assert raw.resolution == 0
    configured = micn.SourceModel.from_file(path, name="Model", resolution=1)
    raw.update_source(configured, name="Override")
    assert raw.resolution == 1 and raw.node.label == "Override"
    assert configured.name == "Model"


def test_source_array(sources):
    data = da.arange(120, chunks=20, dtype="f4").reshape(2, 3, 4, 5)
    with micn.Dataset().volume() as volume:
        source = volume.import_grid(data, axes_order="CZYX", channel=1, resolution=0, pixel_size=(1, 2, 3), unit="nm")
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
    assert source.node.inputs["Scale Mode"].default_value == "Static Scale"
    assert scaled.node.inputs["Scale Mode"].default_value == "Multiscale"
    assert source.channel_index == 1
    np.testing.assert_array_equal(source.affine, np.diag([1, 2, 3, 1]))
    np.testing.assert_array_equal(scaled.affine[:3, 3], [4, 5, 6])
    np.testing.assert_array_equal(scaled.affine[:3, :3], source.affine[:3, :3])


@pytest.mark.parametrize("storage", ["IN_RAM", "PATH"])
def test_inline_sources(sources, storage):
    ds = micn.Dataset(name="Mixed", cache_option=storage, cache_path=sources[0].parent)
    image = np.arange(512, dtype="f4").reshape(8, 8, 8)
    with ds.volume() as volume:
        filtered = volume.import_grid(image, name="Filtered")
        raw = volume.import_grid(sources[0], name="Raw")
        if storage == "PATH":
            with pytest.raises(ValueError, match="IN_RAM"):
                volume.import_grid(sources[0], resolution="dynamic")
        volume.add_channel("Processed", grid=filtered.o.grid)
        volume.add_channel("Original", grid=raw.o.grid)
    mode = "Multiscale" if storage == "IN_RAM" else "Static Scale"
    assert filtered.node.inputs["Scale Mode"].default_value == mode
    assert raw.node.inputs["Scale Mode"].default_value == mode
    assert ds.volume.channels["Processed"].import_node.node == ds.volume.sources["Filtered"].node
    assert ds.volume.sources["Filtered"].channel_index == 0
    assert ds.volume.sources["Raw"].path == str(sources[0])
    if storage == "IN_RAM":
        stream = handlers.stream_for_holder(ds.holder.object)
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
    with ds.volume() as volume:
        added = micn.recipes.volume(volume, raw, name="DNA", shader=viz.volume_shader).import_node
    with ds.surface() as surface:
        micn.recipes.surface(surface, raw, name="DNA", shader=viz.mesh_shader)
    assert added.node == ds.volume.sources["Raw"].node
    assert ds.surface.channels["DNA"].import_node.path == ds.volume.channels["DNA"].import_node.path == added.path
    assert not ds.volume.channels["DNA"].shader.emission
    reader, other = handlers.stream_for_holder(ds.holder.object).channels
    assert reader is not other
    assert not hasattr(reader.channel, "viz")
    assert set(reader.channel.products) == {"grid"}
    assert ds.surface.sources["Raw"].node != added.node
    with ds.volume() as volume:
        micn.recipes.volume(volume, sources[1], name="Signal", shader=micn.VolumeShader(opacity=.4))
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
        combined = tree.nodes["Add Shaders"]
        assert len(combined.inputs) == 1
        combined.node_tree = micn.nodes.shader.AddShaders.create_group(2)
        inputs = combined.inputs
        link = inputs[0].links[0]
        output = link.from_socket
        tree.links.remove(link)
        tree.links.new(output, inputs[-1])
        b = volume.add_channel("B", grid=grid)
    assert b.shader.slot == 0
    for i, channel in enumerate([a, b]):
        np.testing.assert_allclose(channel.shader.colormap.lut(2), micn.ChannelVizModel(ix=i).cmap.lut(2), atol=1e-5)


@pytest.mark.parametrize("dynamic_scale", [False, True])
def test_mixed_import_resolutions(sources, dynamic_scale):
    from .test_volume_sources import write_pyramid

    path = sources[0].with_suffix(".ims")
    write_pyramid(path)
    ds = micn.Dataset(dynamic_scale=dynamic_scale)
    with ds.volume() as volume:
        fixed = volume.import_grid(path, name="Fixed", resolution=1)
        adaptive = volume.import_grid(path, name="Adaptive", resolution="dynamic")
        model = micn.SourceModel.from_file(path, resolution=1)
        auto = volume.import_grid(model, name="Auto", resolution=None)
        with pytest.raises(ValueError, match="resolution"):
            volume.import_grid(model, resolution=0)
        with pytest.raises(ValueError, match="resolution"):
            volume.import_grid(path, resolution=99)
        for node in (fixed, adaptive, auto):
            volume.add_channel(node.node.label, grid=node.o.grid)

    def verify():
        reader = handlers.stream_for_holder(ds.holder.object)
        for node, mode, level in [(fixed, "Static Scale", 1), (adaptive, "Multiscale", 0),
                                  (auto, "Multiscale", 1)]:
            channel, = [c for c in reader.channels if node.node in c.nodes]
            assert node.node.inputs["Scale Mode"].default_value == channel.mode == mode
            assert node.node.inputs["scale"].default_value == channel.channel.data.dataset_resolution == level
            assert len(channel.levels) == 2
            # This small pyramid fits in full. Only the pinned import should use level 1.
            expected = channel.static_level if node is fixed else channel.levels[0]
            assert channel.key[1] == expected.name

    verify()
    attached = micn.Dataset.from_holder(ds.holder.object)
    attached.update(micn.DatasetModel.from_file(path, resolution=0))
    verify()
