"""Check observable results of the Python guide using Blender's evaluated scene."""
import inspect
from math import pi
from pathlib import Path

import bpy
import numpy as np
import pytest

import microscopynodes as micn
from .test_dataset_state import sources

def test_public_api():
    assert Path(micn.__file__).with_name("py.typed").exists()
    for name in micn.api.__all__:
        assert name in micn.__all__
        assert getattr(micn, name) is getattr(micn.api, name)
    assert "source" not in inspect.signature(micn.MultiChannelObject.add_channel).parameters
    for shortcut, factory in [
        (micn.add_image, micn.DatasetModel.from_image),
        (micn.add_labels, micn.DatasetModel.from_labels),
    ]:
        parameters = list(inspect.signature(shortcut).parameters.values())
        assert parameters == list(inspect.signature(factory).parameters.values())


def test_animation_example(example):
    scene = bpy.context.scene
    holder = example("animation")["ds"].holder.object
    assert scene.camera.data.type == "ORTHO"
    scene.frame_set(1)
    start = holder.rotation_euler.z
    scene.frame_set(60)
    assert holder.rotation_euler.z == pytest.approx(start + pi / 2)
    scene.frame_set(1)
    assert holder.rotation_euler.z == pytest.approx(start)


def test_frame_volume_example(example):
    result = example("evaluated")
    assert len(result["means"]) == 2
    assert min(result["means"].values()) < max(result["means"].values())
    ds = micn.Dataset.from_holder(result["ds"].holder.object)
    surface = ds.surface.object
    camera = result["camera"]
    assert camera == bpy.context.scene.camera
    assert camera.data.ortho_scale > 0
    assert surface.hide_render and surface.hide_get()
    assert not ds.volume.object.hide_render


def test_object_means_example(example):
    means = example("evaluated")["object_means"]
    mesh = bpy.data.meshes.new("Samples")
    mesh.from_pydata([(i, 0, 0) for i in range(5)], [], [])
    obj = bpy.data.objects.new("Objects", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mesh.attributes.new("oid", "INT", "POINT").data.foreach_set("value", [1, 1, 2, 1, 2])
    mesh.attributes.new("signal_mean", "FLOAT", "POINT").data.foreach_set("value", [2., 4., 1., np.nan, 7.])
    bpy.context.view_layer.update()
    assert means(obj) == {1: 3., 2: 4.}
    with pytest.raises(ValueError, match="missing"):
        means(obj, signal="missing")


def test_file_mask_example(example):
    ds = example("file_graph")["ds"]
    attached = micn.Dataset.from_holder(ds.holder.object)
    assert attached.volume.sources["Signal"].cache_option == "IN_RAM"
    assert attached.volume.sources["Mask"].cache_option == "TEMPORARY"
    inside, outside = attached.volume.channels.values()
    assert inside.import_node is None and outside.import_node is None
    assert inside.visible and not outside.visible
    assert inside.shader.material == outside.shader.material
    assert inside.grid.socket.node == outside.grid.socket.node
    assert all(n.i.include.socket.default_value for n in attached.volume.sources.values())


def test_edit_imports_example(example):
    result = example("edit_imports")
    obj = micn.Dataset.from_holder(result["holder"]).objects["Signal"]
    signal = obj.sources["Image"]
    assert result["current"].cache_option == "IN_RAM"
    assert result["pending"].cache_option == "TEMPORARY"
    assert result["cached"].cache_option == "TEMPORARY"
    assert Path(signal.applied_settings.path) == result["replacement"]
    assert signal.is_ram and signal.resolution == "dynamic"
    assert signal.requested_settings == signal.applied_settings
    dim, bright, outline = (obj.channels[name] for name in ("Dim", "Bright", "Outline"))
    assert dim.import_node.node == bright.import_node.node == signal.node == result["raw"].node
    assert (dim.shader.opacity, bright.shader.opacity) == pytest.approx((.2, .8))
    assert len(obj.sources) == 2 and outline.import_node.node != signal.node


def test_tracks_example(example):
    obj = example("tracks")["obj"]

    def vertices(frame):
        bpy.context.scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        return len(obj.evaluated_get(graph).data.vertices)

    assert 0 < vertices(2) < vertices(3)


def test_class_layout_example(example, tmp_path):
    result = example("classes")
    layout = result["class_layout"]
    graph = bpy.context.evaluated_depsgraph_get()
    positions = [tuple(instance.matrix_world.translation) for instance in graph.object_instances
                 if instance.is_instance and instance.parent.original == result["obj"]]
    assert sorted(positions) == [(2, 0, 0), (2, 0, 2), (2, 2, 0), (4, 0, 0)]
    invalid = tmp_path / "sparse.csv"
    invalid.write_text("oid,class_id,rank,layer\n0,0,0,0\n2,1,1,1\n")
    with pytest.raises(ValueError, match="one row per oid"):
        layout(str(invalid))


def test_processed_overlay(example):
    result = example("processed")
    ds = result["ds"]
    from microscopynodes.blender_state import streams
    raw, smooth = [c.channel for c in streams.stream_for_holder(ds.holder.object).channels]
    assert raw.data.affine == smooth.data.affine
    np.testing.assert_array_equal(raw.data.data.compute(), result["raw"])
    assert smooth.data.data.compute().var() < result["raw"].var()
    assert ds.volume.channels["Raw"].shader_slot != ds.volume.channels["Smoothed"].shader_slot
