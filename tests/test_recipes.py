"""Granular recipes in Blender-owned graphs."""
import numpy as np
import pytest

import microscopynodes as micn
from microscopynodes.importing import pipeline
from microscopynodes.streaming import handlers
from .test_dataset_state import sources


def test_mixed_recipes_one_job(sources, monkeypatch):
    ds = micn.Dataset()
    labels = np.zeros((8, 8, 8), dtype="uint16")
    labels[1:4, 1:4, 1:4] = 1
    labels[5:7, 5:7, 5:7] = 2
    jobs = []
    prepare = pipeline.prepare_data

    def track(request, **kwargs):
        jobs.append(request)
        return prepare(request, **kwargs)

    monkeypatch.setattr(pipeline, "prepare_data", track)
    with ds.multichannel("Cells") as cells:
        signal = micn.recipes.volume(cells, sources[0], name="Signal", colormap="magma")
        outline = micn.recipes.surface(cells, sources[0], name="Outline", iso_threshold=.35)
        objects = micn.recipes.labelmask(cells, labels, name="Objects")
        assert not jobs
        assert signal.import_node and outline.import_node and objects.import_node
        assert not signal.import_node.is_bound
        signal.shader.opacity = .42
        assert all(s.socket.is_output for s in (signal.grid, outline.mesh, objects.mesh))
    assert len(jobs) == 1
    assert list(cells.channels) == ["Signal", "Outline", "Objects"]
    assert isinstance(signal, micn.VolumeChannel)
    assert isinstance(objects, micn.MeshChannel)
    assert signal.import_node.is_ram and outline.import_node.is_ram
    assert objects.import_node.is_bound
    assert all(c.included for c in (signal, outline, objects))
    assert outline.inputs["Threshold"].value == pytest.approx(.35)
    assert signal.shader.opacity == pytest.approx(.42)
    assert signal.shader._node("Histogram")
    assert objects.shader._node("remap_oid").inputs["# Objects"].default_value == 2
    assert len(handlers.stream_for_holder(ds.holder.object).channels) == 3
    objects.import_node.update_source(labels)
    assert objects.import_node.is_bound
    assert not ds.volume.exists and not ds.surface.exists and not ds.labelmask.exists


def test_recipe_defaults_and_reload(sources):
    ds = micn.Dataset(sources[0], surface=True)
    automatic = next(iter(ds.surface.channels.values())).inputs["Threshold"].value
    with ds.surface() as obj:
        extra = micn.recipes.surface(obj, sources[0], name="Extra")
        other = micn.recipes.surface(obj, sources[1], name="Edited")
        other.inputs["Threshold"].value = .62
    assert extra.inputs["Threshold"].value == pytest.approx(automatic)
    assert other.inputs["Threshold"].value == pytest.approx(.62)
    attached = micn.Dataset.from_holder(ds.holder.object)
    attached.update(micn.DatasetModel.from_file(sources[0], surface=True))
    assert other.import_node.is_bound and other.import_node.path == str(sources[1])
    assert other.inputs["Threshold"].value == pytest.approx(.62)


def test_recipe_example(example):
    graph = example("channel_recipes")["cells"]
    assert graph.channels["Signal"].shader.opacity == pytest.approx(.35)
    assert not graph.channels["Outline"].included
    assert graph.channels["Nuclei"].import_node.is_bound


def test_import_labelmask_storage(sources, tmp_path):
    ds = micn.Dataset()
    labels = np.zeros((8, 8, 8), dtype="uint16")
    labels[2:6, 2:6, 2:6] = 1
    with ds.multichannel("Objects") as obj:
        live = obj.import_labelmask(labels, cache_option="IN_RAM", mesher="openvdb", adaptivity=.25)
        raw = obj.import_labelmask(labels, name="Raw", cache_option="PATH", cache_path=tmp_path)
        output = obj.add_channel("Instances", mesh=raw.o.geometry)
    assert live.is_ram and live.applied_settings.adaptivity == .25
    assert output.import_node.node == raw.node
    assert raw.is_bound
    assert raw.node["_MiN_location"] == "PATH"
    assert ds.holder.object["_MiN_cache_option"] == "IN_RAM"
    raw.update_source(labels)
    assert raw.node["_MiN_location"] == "PATH"


def test_recipe_retry_keeps_channel(sources, monkeypatch):
    ds = micn.Dataset()

    def fail(*args, **kwargs):
        raise RuntimeError("Unavailable source")

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "prepare_data", fail)
        with pytest.raises(RuntimeError, match="Unavailable source"):
            with ds.volume() as obj:
                first = micn.recipes.volume(obj, sources[0], name="Retry")
                first.shader.opacity = .25
    assert not first.import_node.is_bound
    with ds.volume() as obj:
        retried = micn.recipes.volume(obj, sources[0], name="Retry")
    assert retried.import_node.is_bound
    assert retried.import_node.node == first.import_node.node
    assert list(obj.channels) == ["Retry"]
    assert retried.shader.opacity == pytest.approx(.25)
