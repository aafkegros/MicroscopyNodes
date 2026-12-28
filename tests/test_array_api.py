"""Array constructors, live Blender bindings and session-only data."""
import gc
from pathlib import Path
import weakref

import bpy
import dask.array as da
import numpy as np
import pytest
from cmap import Colormap
from nodebpy import geometry as g

import microscopynodes as micn
from microscopynodes.blender_state import import_pipeline
from microscopynodes.streaming import handlers
from microscopynodes.ui.preferences import addon_preferences
from .test_dataset_state import sources


def test_channel_affine_from_pixel_size():
    build = micn.SourceModel.affine_from_pixel_size
    np.testing.assert_array_equal(build(2, axes_order="TYXC"), np.diag([2, 2, 1, 1]))
    np.testing.assert_array_equal(build((1, 2, 3), axes_order="zyx"), np.diag([1, 2, 3, 1]))
    for sizes in ((1, 2), (1, 0, 3), (1, 2, np.inf)):
        with pytest.raises(ValueError, match="pixel sizes"):
            build(sizes, axes_order="zyx")
    with pytest.raises(ValueError, match="either pixel_size or affine"):
        micn.DatasetModel.from_array(np.ones((2, 3)), pixel_size=2, affine=np.eye(4))


def test_five_dimensional_axes():
    data = np.arange(240).reshape(2, 3, 4, 5, 2)
    for model in (micn.DatasetModel.from_array(data), micn.DatasetModel.from_image(data)):
        assert len(model.channels) == 3
        channel = model.channels[1].data
        assert channel.source_axes_order == "tczyx"
        assert channel.axes_order == "tzyx" and channel.frame_end == 1
        np.testing.assert_array_equal(channel.data.compute(), data[:, 1])

    last = micn.DatasetModel.from_image(data, channel_axis=-1)
    assert last.channels[0].data.source_axes_order == "tzyxc"
    np.testing.assert_array_equal(last.channels[1].data.data.compute(), data[..., 1])
    explicit = micn.DatasetModel.from_array(data, axes_order="ctzyx")
    assert explicit.channels[0].data.source_axes_order == "ctzyx"


def test_lazy_calibration_and_defaults():
    data = da.arange(240, chunks=20).reshape(2, 3, 4, 5, 2)
    names = ["DNA-1", "DNA.1"]
    native = micn.DatasetModel.from_array(
        data, axes_order="TZYXC", pixel_size=(1, 2, 3), channel_names=names, unit="nm",
    )
    adapted = micn.DatasetModel.from_image(
        data, axes_order="tzyxc", channel_axis=-1, scale=(3, 2, 1),
        channel_names=names, unit="nm",
    )
    assert [ch.name for ch in native.channels] == ["DNA_1", "DNA_1_001"]
    for ix, (left, right) in enumerate(zip(native.channels, adapted.channels)):
        assert left.viz == right.viz and right.source_name == names[ix]
        assert right.data.source == adapted.channels[0].data.source
        assert right.data._source_array is data
        assert right.data.data.chunks == data.chunks[:-1]
        assert right.data.axes_order == "tzyx" and right.data.frame_end == 1
        assert left.data.affine == right.data.affine
        assert right.data.unit == 1e-9
        np.testing.assert_array_equal(right.data.data.compute(), data[..., ix].compute())

    xy = micn.DatasetModel.from_image(np.ones((4, 5, 2)), channel_axis=-1,
                                      scale=(3, 2), translate=(6, 7))
    assert xy.channels[0].data._source_array is xy.channels[1].data._source_array
    np.testing.assert_array_equal(xy.channels[0].data.affine, [
        [2, 0, 0, 7], [0, 3, 0, 6], [0, 0, 1, 0], [0, 0, 0, 1],
    ])


@pytest.mark.parametrize("kwargs", [
    {}, {"axes_order": "zzyx"}, {"axes_order": "czyx", "channel_axis": 1},
    {"channel_axis": 4}, {"channel_axis": 0, "scale": (2, 3)},
    {"channel_axis": 0, "scale": (0, 1, 2)}, {"channel_axis": 0, "translate": (0, np.nan, 0)},
    {"channel_axis": 0, "channel_names": ["one"]}, {"channel_axis": 0, "colormap": ["red"]},
    {"channel_axis": 0, "opacity": [-1, 1]}, {"channel_axis": 0, "opacity": [1]},
    {"channel_axis": 0, "contrast_limits": [(0.8, 1), (0.2, 0)]},
    {"channel_axis": 0, "contrast_limits": [(0, 1)]},
])
def test_invalid_image_arguments_do_not_create_objects(kwargs):
    count = len(bpy.data.objects)
    with pytest.raises(ValueError):
        micn.add_image(np.zeros((2, 3, 4, 5)), **kwargs)
    assert len(bpy.data.objects) == count


def test_channel_sequences_and_shared_settings():
    data = np.ones((2, 4, 5))
    ranges = [(.1, .6), (.3, .9)]
    gradients = [["black", "cyan"], {0.: "blue", .2: "white", 1.: "red"}]
    model = micn.DatasetModel.from_image(
        data, channel_axis=0, colormap=gradients, contrast_limits=ranges,
    )
    for ch, gradient, limits in zip(model.channels, gradients, ranges):
        assert ch.viz.cmap == Colormap(gradient)
        assert ch.viz.contrast_limits == limits

    shared = Colormap(["blue", "white", "red"])
    model = micn.DatasetModel.from_array(
        data, axes_order="cyx", colormap=shared, contrast_limits=(.2, .8),
    )
    assert all(ch.viz.cmap == shared and ch.viz.contrast_limits == (.2, .8)
               for ch in model.channels)


@pytest.mark.parametrize("name", [
    "volume", "surface", "iso_threshold", "labelmask", "emission", "opacity", "colormap", "contrast_limits",
])
def test_channel_list_requires_exact_length(name):
    for count in (0, 1, 3):
        with pytest.raises(ValueError, match=name):
            micn.DatasetModel.from_array(np.ones((2, 4, 5)), axes_order="cyx", **{name: [None] * count})


def test_affine_validation_and_shared_curve():
    data = np.ones((2, 4, 5))
    for affine in (np.eye(3), np.zeros((4, 4)), np.diag([1, np.nan, 1, 1]), np.diag([0, 1, 1, 1])):
        with pytest.raises(ValueError, match="Affine"):
            micn.DatasetModel.from_array(data, affine=affine)
    curve = [(0., .9), (1., .2)]
    model = micn.DatasetModel.from_image(data, channel_axis=0, contrast_limits=[curve] * 2, opacity=[0, .3])
    assert [ch.viz.contrast_limits for ch in model.channels] == [curve, curve]
    assert [ch.viz.opacity for ch in model.channels] == [0, .3]


def test_image_branch_settings_and_reload(sources):
    curve = [(0., 1.), (.2, .4), (.9, .8)]
    data = np.arange(1024, dtype='f4').reshape(2, 8, 8, 8)
    model = micn.DatasetModel.from_image(data, channel_axis=0, channel_names=["A", "B"],
                        colormap=["cyan", "magenta"], opacity=.7,
                        contrast_limits=[(.1, .7), curve])
    ds = micn.Dataset(model)
    branches = [channel.shader for channel in ds.volume.channels.values()]

    def stops(i):
        ramp = branches[i].contrast.color_ramp
        return [(p.position, p.color[3]) for p in ramp.elements]

    np.testing.assert_allclose(stops(0), [(.1, 0), (.7, 1)])
    np.testing.assert_allclose(stops(1), curve)
    assert branches[0].volume_alpha.inputs["Alpha Multiplier"].default_value == 7
    assert branches[1].volume_alpha.inputs["Alpha Multiplier"].default_value == 7
    assert len(branches[1].alpha_ramp.color_ramp.elements) == 2
    branches[1].contrast.color_ramp.elements[1].position = .3
    ds.update(model, update_settings=False)
    assert stops(1)[1][0] == pytest.approx(.3)
    ds.update(model, update_data=False)
    np.testing.assert_allclose(stops(1), curve)


@pytest.mark.parametrize("add, factory, representation", [
    (micn.add_image, micn.DatasetModel.from_image, "volume"),
    (micn.add_labels, micn.DatasetModel.from_labels, "labelmask"),
])
def test_adapter_emission(sources, add, factory, representation):
    data = np.zeros((2, 8, 8, 8), dtype="u2")
    data[:, 2:6, 2:6, 2:6] = 1
    model = factory(data, channel_axis=0, emission=False)
    assert all(not ch.viz.emission for ch in model.channels)
    with pytest.raises(ValueError, match="emission"):
        add(data, channel_axis=0, emission=[True])
    ds = add(data, channel_axis=0, channel_names=["A", "B"], emission=[False, None])
    channels = getattr(ds, representation).channels
    assert not channels["A"].shader.emission
    assert channels["B"].shader.emission


def test_label_export_and_ram_rejection(sources):
    data = np.zeros((8, 8, 8), dtype="u2")
    data[2:6, 2:6, 2:6] = 4
    with pytest.raises(TypeError, match="integer"):
        micn.add_labels(data.astype(float))
    with pytest.raises(ValueError, match="IN_RAM"):
        micn.add_labels(data, cache_option="IN_RAM")
    ds = micn.add_labels(data, channel_names=["Objects"], colormap="viridis")
    assert ds.holder.object["_MiN_cache_option"] == "TEMPORARY"
    assert ds.labelmask.exists and not ds.volume.exists and not ds.surface.exists
    assert ds.labelmask.sources["Objects"].node == ds.labelmask.channels["Objects"].import_node.node
    assert handlers.stream_for_holder(ds.holder.object) is None


def test_empty_label_frame_is_cached(sources, tmp_path):
    from microscopynodes.io.cache.labelmask import LabelmaskIO

    data = np.zeros((2, 8, 8), dtype=bool)
    data[1, 2:6, 2:6] = True
    model = micn.DatasetModel.from_labels(data, axes_order="tyx", cache_option="PATH", cache_path=tmp_path)
    from microscopynodes.blender_state import import_pipeline
    job = import_pipeline.prepare_data(import_pipeline.build_request(model))
    try:
        artifact = job.model.channels[0].products["label_mesh"]
    finally:
        job.close()
    assert len(artifact.constructors) == 2
    assert all(map(LabelmaskIO().cached, artifact.constructors))
    assert artifact.metadata["max"] == 1


def test_array_stream_uses_live_instances(sources, monkeypatch):
    scene = bpy.context.scene
    scene.frame_set(0)
    reads = []
    from microscopynodes.streaming import multiscale
    read = multiscale.read_plans

    def track(batch):
        reads.extend((plan.level.source["channel"], frame) for plan, frame, *_ in batch)
        return read(batch)

    monkeypatch.setattr(multiscale, "read_plans", track)
    data = da.ones((2, 2, 8, 8, 8), chunks=(1, 1, 4, 4, 4), dtype="f4")
    model = micn.DatasetModel.from_image(data, axes_order="tczyx", channel_names=["A", "B"])
    model.channels[0].viz.surface = True
    ds = micn.Dataset(model)
    stream = handlers.stream_for_holder(ds.holder.object)
    a, b = stream.channels
    assert len(a.nodes) == 2 and len(b.nodes) == 1
    assert reads == [(0, 0), (1, 0)]
    initial = stream.last_budget
    include = ds.volume.channels["A"].inputs["Include"]
    ds.surface.channels["A"].inputs["Include"].value = False
    include.value = False
    with ds.volume() as volume:
        # A disconnected but included duplicate remains a consumer.
        extra = micn.nodes.geometry.ImportMicroscopyVolume(
            holder=ds.holder.object, source="In RAM", include=True,
        ).node
        extra["_MiN_source_id"] = ds.volume.sources["A"].node["_MiN_source_id"]
        extra["_MiN_binding_id"] = ds.volume.sources["A"].node["_MiN_binding_id"]
    assert a.nodes == [extra] and stream.last_budget == initial
    scene.frame_set(1)
    assert reads[-2:] == [(0, 1), (1, 1)]
    with ds.volume() as volume:
        volume.node_tree.nodes.remove(extra)
    assert not a.key and b.key and stream.last_budget == 2 * initial
    assert set(handlers.pool.limits[stream.registration]) == {1}
    include.keyframe_insert(frame=1)
    include.value = True
    include.keyframe_insert(frame=0)
    scene.frame_set(0)
    assert a.enabled and a.key[0] == 0
    scene.frame_set(1)
    assert not a.enabled and not a.key


def test_array_lifetime_and_cross_object_reads(sources):
    data = da.ones((6, 6, 6), chunks=3)
    ref = weakref.ref(data)
    ds = micn.add_image(data)
    holder = ds.holder.object
    with ds.surface() as surface:
        grid = surface.read_grid(ds.volume.channels["Channel 0"])
        surface.add_channel("Shape", mesh=g.GridToMesh(grid=grid).o.mesh)
    ds.volume.object.hide_set(True)
    del ds, data, surface
    gc.collect()
    handlers._refresh_scene(bpy.context.scene)
    assert ref() is not None
    assert handlers.stream_for_holder(holder).channels[0].visible
    bpy.data.objects.remove(holder, do_unlink=True)
    handlers._refresh_scene(bpy.context.scene)
    gc.collect()
    assert ref() is None


def test_array_cache_switch_and_cancellation(sources, tmp_path):
    model = micn.DatasetModel.from_image(np.ones((5, 6, 7), dtype="f4"))
    ds = micn.Dataset(model)
    holder = ds.holder.object
    previous = handlers.stream_for_holder(holder)
    request = import_pipeline.build_request(model, holder=holder)
    job = import_pipeline.prepare_data(request, modal=True)
    job.close()
    assert handlers.stream_for_holder(holder) is previous
    model = model.model_copy(update={"cache_option": "PATH", "cache_path": str(tmp_path)})
    ds.update(model, update_settings=False)
    assert handlers.stream_for_holder(holder) is None
    ch = next(iter(ds.volume.sources.values()))
    assert Path(ch.node.inputs["cache_dir"].default_value) == tmp_path
    assert ch.node.inputs["Source"].default_value == "VDB"


@pytest.mark.parametrize("script", ["calibrated", "multiple_sources", "masking", "quickstart", "projection", "shading", "intensity"])
def test_array_examples(script, example):
    example(script)


def test_auto_culling_without_viewport_and_on_return(sources, monkeypatch):
    from mathutils import Matrix
    from microscopynodes.streaming import viewport

    scene = bpy.context.scene
    scene.frame_set(0)
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", "AUTO")
    monkeypatch.setattr(prefs, "ram_limit_mib", 1)
    projection = None
    monkeypatch.setattr(viewport, "_viewport_projection", lambda window: projection)
    model = micn.DatasetModel.from_image(
        da.ones((2, 48, 48, 48), chunks=(1, 8, 8, 8), dtype="f4"), axes_order="tzyx",
    )
    model.dynamic_scale = True
    ds = micn.Dataset(model)
    stream = handlers.stream_for_holder(ds.holder.object)
    channel, = stream.channels
    assert channel.view is None and channel.key
    assert channel.step == (2, 2, 2) and stream.last_budget == 1 << 20

    # A viewport looking away culls the source and frees its allocation.
    away = Matrix.Translation((1e6, 0, 0))
    projection = away
    handlers._refresh_scene(scene)
    assert channel.view is not None and channel.key == () and stream.last_budget == 0

    projection = None
    handlers._refresh_scene(scene)
    assert channel.view is None and channel.key[0] == 0
    scene.frame_set(1)
    assert channel.key[0] == 1 and channel.step == (2, 2, 2)

    # Fixed resolution must still respect the same limit.
    next(iter(ds.volume.sources.values())).node.inputs["Scale Mode"].default_value = "Static Scale"
    handlers._refresh_scene(scene)
    assert channel.key == () and "RAM Limit" in channel.error
    projection = away
    handlers._refresh_scene(scene)
    assert channel.view is not None and channel.error is None and stream.last_budget == 0
    assert prefs.ram_view == "AUTO"


def test_dynamic_array_budget_and_undo_rebind(sources, monkeypatch):
    scene = bpy.context.scene
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
    model = micn.DatasetModel.from_image(da.ones((48, 48, 48), chunks=8, dtype="f4"))
    model.dynamic_scale = True
    ds = micn.Dataset(model)
    stream = handlers.stream_for_holder(ds.holder.object)
    channel, = stream.channels
    assert channel.key and channel.step == (2, 2, 2)
    node = next(iter(ds.volume.sources.values())).node
    node.inputs["Scale Mode"].default_value = "Static Scale"
    handlers._refresh_scene(scene)
    assert not channel.key and "RAM Limit" in channel.error
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 8)
    handlers._history_changed()
    handlers._refresh_scene(scene)
    assert handlers.stream_for_holder(ds.holder.object) is stream
    assert channel.key and channel.step == (1, 1, 1)


@pytest.mark.parametrize("scripted", [False, True])
def test_incremental_array_bounds_and_timing(sources, scripted):
    scene = bpy.context.scene
    scene.frame_set(0)
    ds = micn.add_image(np.ones((4, 5, 6)), channel_names=["Raw"], scale=(3, 2, 1))
    holder = ds.holder.object
    holder.location.x += 3
    holder.rotation_euler.z = 0.4
    bpy.context.view_layer.update()
    node = ds.volume.sources["Raw"].node

    def first_voxel():
        offset = [node.inputs[f"Affine {axis}T"].default_value for axis in "XYZ"]
        return np.asarray(holder.matrix_world) @ np.array([*offset, 1])

    original = first_voxel()
    extra = micn.DatasetModel.from_image(
        np.ones((3, 2, 3, 4)), axes_order="tzyx", channel_names=["Processed"],
        translate=(-4, -2, -1),
    ).channels[0]
    with pytest.raises(ValueError, match="units"):
        with ds.volume() as volume:
            micn.recipes.volume(volume, np.ones((5, 6)), unit="nm", name="Other")
    attached = micn.Dataset.from_holder(holder)
    if scripted:
        with attached.multichannel("Processed data") as volume:
            volume.import_grid(extra.source)
        added = ds.objects["Processed data"].sources["Processed"]
        assert not volume.channels
    else:
        with attached.volume() as volume:
            added = micn.recipes.volume(volume, extra.source).import_node
    bpy.context.view_layer.update()
    assert added.channel_index == 0 and added.node["_MiN_source_id"] == "ch_id1"
    np.testing.assert_allclose(added.affine, extra.source.affine)
    np.testing.assert_allclose(first_voxel(), original, atol=1e-5)
    np.testing.assert_allclose(ds.holder.dataset_intermediate_bbox[0], [-1.5, -2.5, -4.5])
    np.testing.assert_allclose(ds.holder.dataset_intermediate_bbox[1], [5.5, 9, 10.5])
    stream = handlers.stream_for_holder(holder)
    assert stream.frame_end == 2
    scene.frame_set(2)
    assert [ch.key[0] for ch in stream.channels] == [0, 2]


def test_anonymous_export_stays_local_in_mixed_job(sources, monkeypatch, tmp_path):
    from types import SimpleNamespace

    model = micn.DatasetModel(
        channels=[micn.SourceModel.from_array(np.ones((4, 4, 4)), name="Computed"), micn.SourceModel.from_file(sources[0], name="Raw")],
        cache_option="PATH", cache_path=str(tmp_path),
    )
    request = import_pipeline.build_request(model)
    sent = []

    def worker(files, **kwargs):
        sent.extend(ch.data.source for ch in files.channels)
        return SimpleNamespace(
            poll=lambda: 0, close=lambda: None,
            result=lambda: import_pipeline.generate_local_files(files),
        )

    monkeypatch.setattr(import_pipeline, "LocalFileProcess", worker)
    job = import_pipeline.prepare_data(request, modal=True)
    try:
        assert sent == [str(sources[0])]
        assert job.poll(bpy.context) and all(ch.files_ready for ch in job.model.channels)
        assert job.model.channels[0].data.data is model.channels[0].data.data
    finally:
        job.close()


def test_excluded_inline_array_defers_first_read(sources):
    from dask import delayed

    reads = []

    @delayed
    def pixels():
        reads.append(True)
        return np.ones((5, 6), dtype="f4")

    data = da.from_delayed(pixels(), shape=(5, 6), dtype="f4")
    ds = micn.Dataset()
    with ds.volume() as volume:
        raw = volume.import_grid(data)
        raw.node.inputs["Include"].default_value = False
    stream = handlers.stream_for_holder(ds.holder.object)
    assert not reads and stream.last_budget == 0
    with ds.volume():
        raw.node.inputs["Include"].default_value = True
    assert reads == [True] and stream.channels[0].key


def test_interrupted_custom_edit_releases_array(sources):
    ds = micn.Dataset()
    data = da.ones((4, 4, 4), chunks=2)
    ref = weakref.ref(data)
    with pytest.raises(RuntimeError, match="interrupted"):
        with ds.volume() as volume:
            volume.import_grid(data, name="Unfinished")
            raise RuntimeError("interrupted")
    del data
    gc.collect()
    assert ref() is None
    assert micn.Dataset.from_holder(ds.holder.object).volume.sources["Unfinished"].node.get("_MiN_unloaded")
    assert handlers.stream_for_holder(ds.holder.object) is None
    assert "_MiN_dataset_intermediate_bbox" not in ds.holder.object
