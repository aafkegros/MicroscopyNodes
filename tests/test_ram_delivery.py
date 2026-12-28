"""Delivery of independent views through live Blender imports."""
import time

import bpy
import databpy as db
import dask.array as da
from mathutils import Matrix
import numpy as np
import pytest
import zarr

import microscopynodes as micn
from microscopynodes.streaming import handlers, viewport
from microscopynodes.nodes.geometry import affine
from microscopynodes.ui.preferences import addon_preferences
from .test_ram_baseline import image, crop, verify


def paired_view(image, monkeypatch):
    model = micn.DatasetModel.from_file(image, resolution=0)
    model.channels = model.channels[:1]
    model.channels[0].viz.surface = model.channels[0].viz.volume = True
    ds = micn.Dataset(model)
    volume = next(iter(ds.volume.sources.values()))
    surface = next(iter(ds.surface.sources.values()))
    reader = handlers.stream_for_holder(ds.holder.object)
    bpy.context.view_layer.update()
    world = ds.volume.object.matrix_world @ Matrix(affine.read(volume.node))
    projection = Matrix(crop(0).clip) @ world.inverted()
    monkeypatch.setattr(addon_preferences(), "ram_view", "AUTO")
    monkeypatch.setattr(viewport, "_viewport_projection", lambda _: projection)
    return ds, reader, volume, surface


def test_move_one_instance_and_rejoin(image, monkeypatch):
    ds, reader, volume, surface = paired_view(image, monkeypatch)
    reader.refresh(interactive=False)
    initial, = reader.channels
    original = surface.affine
    bounds = ds.holder.dataset_intermediate_bbox.copy()
    shifted = original.copy()
    shifted[:3, 3] -= shifted[:3, 0] * 8
    reads = []
    read = handlers.pool.read_sync

    def track(client, jobs):
        reads.extend(jobs)
        return read(client, jobs)

    monkeypatch.setattr(handlers.pool, "read_sync", track)
    surface.update_affine(shifted)
    assert len(reads) == 1 and reads[0][0].lo == (8, 0, 0)
    assert initial.nodes == [volume.node]
    np.testing.assert_array_equal(volume.affine, original)
    np.testing.assert_array_equal(ds.holder.dataset_intermediate_bbox, bounds)
    expected = {c: (0, 0, 0) if c is initial else (8, 0, 0) for c in reader.channels}
    assert len(reader.holder.data.vertices) == 128
    verify(reader, expected, zarr.open_group(image, mode="r"))
    surface.update_affine(original)
    assert len(reads) == 1
    assert len(reader.holder.data.vertices) == 64
    assert set(initial.nodes) == {volume.node, surface.node}
    verify(reader, {initial: (0, 0, 0)}, zarr.open_group(image, mode="r"))


@pytest.mark.parametrize("change", ["delete", "move", "replace"])
def test_obsolete_transfer_cannot_commit(image, monkeypatch, change):
    ds, reader, volume, surface = paired_view(image, monkeypatch)
    before = db.named_attribute(reader.holder, "position").copy()
    assert not reader.refresh(interactive=True)
    assert reader in handlers.pool.inflight
    if change == "delete":
        ds.surface.node_tree.nodes.remove(surface.node)
    elif change == "replace":
        surface.update_source(micn.SourceModel.from_file(image, channel=1))
        assert handlers.stream_for_holder(reader.holder) is not reader
        assert reader not in handlers.pool.tickets
        assert surface.node.inputs["channel_ix"].default_value == 1
        return
    else:
        surface.node.inputs["Affine XT"].default_value -= 8
    deadline = time.monotonic() + 30
    while reader in handlers.pool.tickets:
        assert time.monotonic() < deadline
        assert not reader.pump()
        time.sleep(.005)
    np.testing.assert_array_equal(db.named_attribute(reader.holder, "position"), before)
    assert volume.node.inputs["Size X"].default_value == 24
    reader.refresh(interactive=False)
    assert volume.node.inputs["Size X"].default_value == 16
    if change == "move":
        assert surface.node.inputs["Grid Origin"].default_value[0] == 8
    else:
        assert reader.channels[0].nodes == [volume.node]


def test_mixed_append_failure_preserves_live_samples(image, monkeypatch):
    ds, reader, volume, surface = paired_view(image, monkeypatch)
    before = db.named_attribute(reader.holder, "position").copy()

    def fail(*args):
        raise RuntimeError("local read failed")

    monkeypatch.setattr(handlers.pool, "local_result", fail)
    with pytest.raises(RuntimeError, match="local read failed"):
        with ds.volume() as obj:
            micn.recipes.volume(obj, np.ones((3, 4, 24)), name="Broken")
    assert handlers.stream_for_holder(reader.holder) is reader
    assert not handlers.pool.tickets
    np.testing.assert_array_equal(db.named_attribute(reader.holder, "position"), before)
    assert volume.node.inputs["Size X"].default_value == surface.node.inputs["Size X"].default_value == 24


def test_first_signal_normalization_survives_view_changes(image, monkeypatch):
    scene = bpy.context.scene
    scene.frame_set(0)
    data = np.zeros((2, 3, 4, 24), dtype="f4")
    data[1, :, :, :16] = 2
    data[1, :, :, 16:] = 4
    model = micn.DatasetModel.from_array(da.from_array(data, chunks=(1, 3, 4, 8)),
                                         axes_order="tzyx", channel_names=["DNA"])
    model.channels[0].viz.surface = True
    ds = micn.Dataset(model)
    reader = handlers.stream_for_holder(ds.holder.object)
    volume = ds.volume.sources["DNA"]
    surface = ds.surface.sources["DNA"]
    bpy.context.view_layer.update()
    world = ds.volume.object.matrix_world @ Matrix(affine.read(volume.node))
    projection = Matrix(crop(0).clip) @ world.inverted()
    monkeypatch.setattr(addon_preferences(), "ram_view", "AUTO")
    monkeypatch.setattr(viewport, "_viewport_projection", lambda _: projection)
    shifted = surface.affine
    shifted[0, 3] -= 8
    surface.update_affine(shifted)
    scene.frame_set(1)
    assert volume.node.inputs["Original Maximum"].default_value == 2
    assert surface.node.inputs["Original Maximum"].default_value == 4
    surface.update_affine(volume.affine)

    def verify_peaks():
        packed = db.named_attribute(reader.holder, "position").reshape(-1)
        for source, expected in [(volume, 1.), (surface, .5)]:
            start = 3 * source.node.inputs["Vertex Offset"].default_value
            np.testing.assert_array_equal(packed[start:start + 192], expected)
        assert len(reader.holder.data.vertices) == 128

    verify_peaks()
    ds.surface.channels["DNA"].inputs["Include"].value = False
    reader.refresh(interactive=False)
    assert len(reader.holder.data.vertices) == 64
    ds.surface.channels["DNA"].inputs["Include"].value = True
    reader.refresh(interactive=False)
    verify_peaks()
