"""Public constructor dispatch and Pydantic boundaries in an empty Blender scene."""
import bpy
import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

import microscopynodes as micn
from .test_file_api import source


def test_file_settings(source):
    ds = micn.Dataset(source, name="EM", resolution="dynamic", emission=False,
                      colormap="viridis", opacity=4)
    assert ds.holder.object.name == "EM"
    assert ds.holder.object["_MiN_scale"] == "DYNAMIC"
    channel, = ds.volume.channels.values()
    assert not channel.shader.emission
    assert channel.shader.opacity == pytest.approx(4)


def test_array_settings(source):
    data = np.ones((2, 4, 4, 4), dtype="f4")
    ds = micn.Dataset(data, axes_order="czyx", pixel_size=(1., 2., 3.),
                      channel_names=["DNA", "Actin"], colormap=[None, "magenta"],
                      emission=[True, False], opacity=[.2, .4])
    dna, actin = ds.volume.channels.values()
    assert dna.shader.emission and not actin.shader.emission
    assert actin.shader.opacity == pytest.approx(.4)
    assert ds.holder.dataset_intermediate_bbox[2] == pytest.approx([4., 8., 12.])


def test_surface_thresholds(source):
    data = np.arange(1024, dtype="f4").reshape(2, 8, 8, 8)
    ds = micn.Dataset(data, axes_order="czyx", surface=True, iso_threshold=[.73, None],
                      contrast_limits=(.2, .8))
    first, second = ds.surface.channels.values()
    assert first.inputs["Threshold"].value == pytest.approx(.73)
    assert second.inputs["Threshold"].value != pytest.approx(.73)
    for channel in ds.volume.channels.values():
        assert channel.shader.contrast_limits == pytest.approx((.2, .8))
    model = micn.DatasetModel.from_array(data, axes_order="czyx", iso_threshold=.45)
    assert all(ch.viz.iso_threshold == .45 and not ch.viz.surface for ch in model.channels)


@pytest.mark.parametrize("iso_threshold", [-.01, 1.1, np.nan, np.inf])
def test_invalid_surface_threshold(source, iso_threshold):
    with pytest.raises(ValidationError, match="iso_threshold"):
        micn.Dataset(source, surface=True, iso_threshold=iso_threshold)
    assert not bpy.context.scene.objects


def test_independent_representations(source):
    data = np.ones((3, 5, 5, 5), dtype="f4")
    ds = micn.Dataset(
        data, axes_order="czyx", channel_names=["Volume", "Both", "Surface"],
        volume=[None, True, False], surface=[None, True, True], emission=[None, False, True],
    )
    attached = micn.Dataset.from_holder(ds.holder.object)
    assert set(attached.volume.channels) == {"Volume", "Both"}
    assert set(attached.surface.channels) == {"Both", "Surface"}
    assert attached.volume.channels["Volume"].shader.emission
    assert not attached.volume.channels["Both"].shader.emission
    assert not attached.surface.channels["Both"].shader.emission
    attached.surface.channels["Both"].shader.emission = True
    assert ds.surface.channels["Both"].shader.emission
    assert not ds.volume.channels["Both"].shader.emission


def test_file_representation_defaults(source):
    original = micn.DatasetModel.from_file(source)
    model = micn.DatasetModel.from_file(
        source, volume=[None], surface=[None], labelmask=[None], emission=[None],
        colormap=[None], opacity=[None], contrast_limits=[None],
    )
    assert model.channels[0].viz.model_dump_json() == original.channels[0].viz.model_dump_json()
    ds = micn.Dataset(source, volume=False, surface=True, emission=False)
    assert not ds.volume.exists
    channel, = ds.surface.channels.values()
    assert not channel.shader.emission


def test_mixed_labelmask_array(source):
    data = np.zeros((2, 8, 8, 8), dtype="u2")
    data[:, 2:6, 2:6, 2:6] = 4
    ds = micn.Dataset(
        data, axes_order="czyx", channel_names=["Signal", "Cells"], cache_option="TEMPORARY",
        labelmask=[None, True], volume=[True, False],
    )
    assert set(ds.volume.channels) == {"Signal"}
    assert set(ds.labelmask.channels) == {"Cells"}


def test_per_channel_defaults():
    data = np.ones((2, 4, 4, 4))
    model = micn.DatasetModel.from_array(
        data, axes_order="czyx", surface=True, opacity=[0., None], emission=[False, None],
        contrast_limits=[[(0., 0.), (.5, .2), (1., 1.)], None],
    )
    first, second = (ch.viz for ch in model.channels)
    assert first.surface and second.surface and first.volume and second.volume
    assert first.contrast_limits[1] == (.5, .2) and first.opacity == 0 and not first.emission
    assert second.contrast_limits is None and second.opacity is None and second.emission


def test_channels(source):
    raw = micn.SourceModel.from_file(source, name="Raw")
    processed = micn.SourceModel.from_array(np.ones((4, 4, 4), dtype="f4"), name="Filtered")
    ds = micn.Dataset(channels=[raw, micn.ChannelModel(source=processed)], name="Composite")
    assert ds.holder.object.name == "Composite"
    assert set(ds.volume.channels) == {"Raw", "Filtered"}
    assert not hasattr(ds, "model")


@pytest.mark.parametrize("kind", ["json", "mapping", "model"])
def test_parse_configuration(source, kind):
    adapter = TypeAdapter(micn.Dataset)
    model = micn.DatasetModel.from_file(source)
    model.name = "Parsed"
    payload = model.model_dump_json()
    parsed = micn.DatasetModel.model_validate_json(payload)
    assert parsed.model_dump_json() == payload
    assert adapter.json_schema()["properties"]["channels"]
    assert not bpy.context.scene.objects
    if kind == "json":
        ds = adapter.validate_json(payload)
    elif kind == "mapping":
        ds = micn.Dataset(parsed.model_dump())
    else:
        ds = adapter.validate_python(parsed)
    assert ds.holder.object.name == "Parsed"
    assert ds.volume.channels
    count = len(bpy.context.scene.objects)
    assert adapter.validate_python(ds) is ds
    assert len(bpy.context.scene.objects) == count


def test_parse_channel_defaults(source):
    raw = micn.SourceModel.from_file(source, name="Raw")
    parsed = micn.DatasetModel.model_validate({
        "channels": [raw, {"source": raw.model_dump(), "viz": {"emission": False}}],
    })
    first, second = parsed.channels
    assert (first.viz.ix, second.viz.ix) == (0, 1)
    assert second.name.startswith("Raw") and second.name != first.name
    assert not second.viz.emission
    with pytest.raises(ValidationError):
        micn.DatasetModel.model_validate({"channels": None})
    assert not bpy.context.scene.objects


def test_invalid_arguments_before_scene_changes(source):
    with pytest.raises(TypeError):
        micn.Dataset(source, "name")
    with pytest.raises(TypeError):
        micn.Dataset(source, channels=[])
    with pytest.raises(ValidationError):
        TypeAdapter(micn.Dataset).validate_python({"channels": []})
    with pytest.raises(ValueError, match="emission"):
        micn.Dataset(source, emission=[True, False])
    assert not bpy.context.scene.objects
