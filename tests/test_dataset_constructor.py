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
