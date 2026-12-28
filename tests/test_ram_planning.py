"""Scene-wide planning leaves import settings in Blender and respects live storage."""
from unittest.mock import Mock

import bpy
import dask.array as da
import numpy as np
import pytest
from mathutils import Matrix

import microscopynodes as micn
from microscopynodes.streaming import handlers, viewport
from microscopynodes.streaming.dataset import StreamingDataset
from microscopynodes.streaming.multiscale import Level, ViewBudgetExceeded, plan_dynamic, plan_view
from microscopynodes.ui.preferences import addon_preferences
from .test_dataset_state import sources
from .test_ram_requests import paired_model


@pytest.mark.parametrize("mode", ["AUTO", "CAMERA"])
def test_one_projection_and_all_plans_before_dispatch(sources, monkeypatch, mode):
    scene = bpy.context.scene
    datasets = [micn.Dataset(paired_model()) for _ in range(2)]
    readers = [handlers.stream_for_holder(ds.holder.object) for ds in datasets]
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", mode)
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    monkeypatch.setattr(prefs, "ram_limit_mib", 16)
    projection = Mock(return_value=Matrix.Scale(.01, 4))
    monkeypatch.setattr(viewport, "_viewport_projection" if mode == "AUTO" else "_camera_projection", projection)
    called = []

    def dispatch(reader, **kwargs):
        assert all(r.last_budget == 8 << 20 for r in readers)
        assert all(len(r.channels) == 1 for r in readers)
        for r in readers:
            group, = r.channels
            assert len(group.requests) == 2 and group.last_view
        called.append(reader)

    monkeypatch.setattr(StreamingDataset, "pump", dispatch)
    handlers._refresh_scene(scene)
    projection.assert_called_once()
    assert called == readers


def test_equal_views_and_independent_scale_choices(sources, monkeypatch):
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
    ds = micn.Dataset(paired_model(28))
    reader = handlers.stream_for_holder(ds.holder.object)
    assert len(reader.channels) == 1 and reader.last_budget == 1 << 20
    vertices = len(reader.holder.data.vertices)
    assert vertices == (28**3 + 2) // 3
    volume = ds.volume.sources["DNA"].node
    surface = ds.surface.sources["DNA"].node
    ds.surface.channels["DNA"].inputs["Include"].value = False
    handlers._refresh_scene(bpy.context.scene)
    assert len(reader.channels) == 1 and len(reader.holder.data.vertices) == vertices
    ds.surface.channels["DNA"].inputs["Include"].value = True
    surface.inputs["Scale Mode"].default_value = "Multiscale"
    handlers._refresh_scene(bpy.context.scene)
    assert reader.last_budget == 1 << 19
    plans = {g.requests[0].node: g for g in reader.channels}
    assert not plans[volume].key and "RAM Limit" in plans[volume].error
    assert tuple(surface.inputs["Voxel Size"].default_value) == (2, 2, 2)
    assert surface.inputs["Size X"].default_value == 14
    assert volume.inputs["Scale Mode"].default_value == "Static Scale"
    assert surface.inputs["Scale Mode"].default_value == "Multiscale"
    ds.volume.channels["DNA"].inputs["Include"].value = False
    handlers._refresh_scene(bpy.context.scene)
    assert reader.last_budget == 1 << 20
    channel, = reader.channels
    assert not channel.error and channel.shape == (28, 28, 28)


def test_different_crops_have_separate_plans(sources, monkeypatch):
    ds = micn.Dataset(paired_model(24))
    reader = handlers.stream_for_holder(ds.holder.object)
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", "AUTO")
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    projection = Matrix.Scale(.25, 4) @ reader.holder.matrix_world.inverted()
    monkeypatch.setattr(viewport, "_viewport_projection", lambda _: projection)
    second = ds.surface.sources["DNA"].node
    second.inputs["Affine XT"].default_value -= 16.
    reader.refresh(interactive=False)
    assert len(reader.channels) == 2
    assert len({g.origin for g in reader.channels}) == 2
    assert len({g.vertex_offset for g in reader.channels}) == 2
    for g in reader.channels:
        node, = g.nodes
        assert tuple(node.inputs["Grid Origin"].default_value) == g.origin
        assert node.inputs["Vertex Offset"].default_value == g.vertex_offset
        assert node.inputs["Size X"].default_value == g.shape[0] < 24


def test_previous_mesh_and_repack_constrain_plan():
    data = da.ones((1, 16, 16, 16), chunks=(1, 4, 4, 4), dtype="f4")
    level = Level("fine", data, (1, 1, 1), (0, 0, 0), 256)
    budget = 144 << 10
    assert plan_view([level], None, budget).level is level
    # The previous holder and the snapshot used during partial repacking
    # coexist with the new float32 range and the aligned XYZ staging array.
    old = 48 << 10
    with pytest.raises(ViewBudgetExceeded, match="RAM Limit"):
        plan_view([level], None, budget, resident=old)
    plan = plan_dynamic([level], None, budget, resident=old)
    assert plan.level.stride == (2, 2, 2)
    voxels = int(np.prod(np.subtract(plan.hi, plan.lo)))
    packed = (voxels + 2) // 3 * 12
    assert 2 * old + packed + voxels * 4 + budget // 4 <= budget
    assert old + 2 * voxels * 4 + 2 + plan.batch_size * level.block_bytes + budget // 4 <= budget


def test_replacement_and_draining_transfer_are_charged_once(monkeypatch):
    from types import SimpleNamespace

    class Reader:
        def __init__(self, count, size):
            self.channels = [SimpleNamespace(visible=True, demand=i) for i in range(count)]
            self.last_budget = 4096
            self.resident_bytes = lambda: size

    active = Reader(2, 1200)
    inactive = Reader(0, 120)
    budgets = {active: 4096, inactive: 0}
    from microscopynodes.streaming.reader_process import ReaderPool
    pool = ReaderPool()
    pool.reader = SimpleNamespace(buffer=SimpleNamespace(size=480), shapes=[(120,)])
    pool.inflight[active] = SimpleNamespace(indices=(0,))
    monkeypatch.setattr(handlers, "pool", pool)
    handlers._reserve(budgets)
    assert active.resident_per_view == (1200 + 120) // 2

    # A replacement has a separate registration but the same packed mesh.
    replacement = Reader(2, 1200)
    handlers._reserve({replacement: 4096, inactive: 0})
    assert replacement.resident_per_view == (1200 + 120 + 480) // 2
    pool.reader.shapes = [(60,), (60,)]
    handlers._reserve(budgets)
    assert active.resident_per_view == (1200 + 120 + 240) // 2
    pool.inflight.clear()
    handlers._reserve(budgets)
    assert active.resident_per_view == replacement.resident_per_view
