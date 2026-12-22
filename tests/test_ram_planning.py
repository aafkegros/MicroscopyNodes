"""Scene-wide planning leaves import settings in Blender and respects live storage."""
from unittest.mock import Mock

import bpy
import dask.array as da
import numpy as np
import pytest
from mathutils import Matrix

import microscopynodes as micn
from microscopynodes.blender_state import in_memory, streams
from microscopynodes.io.multiscale import Level, ViewBudgetExceeded, plan_dynamic, plan_view
from microscopynodes.ui.preferences import addon_preferences
from .test_dataset_state import sources
from .test_ram_requests import paired_model


@pytest.mark.parametrize("mode", ["AUTO", "CAMERA"])
def test_one_projection_and_all_plans_before_dispatch(sources, monkeypatch, mode):
    scene = bpy.context.scene
    datasets = [micn.load(paired_model()) for _ in range(2)]
    readers = [streams.stream_for_holder(ds.holder.object) for ds in datasets]
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", mode)
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    monkeypatch.setattr(prefs, "ram_limit_mib", 16)
    projection = Mock(return_value=Matrix.Scale(.01, 4))
    monkeypatch.setattr(in_memory, "_viewport_projection" if mode == "AUTO" else "_camera_projection", projection)
    called = []

    def dispatch(reader, **kwargs):
        assert all(r.last_budget == 8 << 20 for r in readers)
        assert all(len(r.channels[0].views) == 1 for r in readers)
        for r in readers:
            group, = r.channels[0].views.values()
            assert len(group.requests) == 2 and group.plan is not None
        called.append(reader)

    monkeypatch.setattr(in_memory.StreamingDataset, "pump", dispatch)
    streams._refresh_scene(scene)
    projection.assert_called_once()
    assert called == readers


def test_equal_views_and_independent_scale_choices(sources, monkeypatch):
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 1)
    ds = micn.load(paired_model(28))
    reader = streams.stream_for_holder(ds.holder.object)
    channel, = reader.channels
    assert len(channel.views) == 1 and reader.last_budget == 1 << 20
    vertices = len(reader.holder.data.vertices)
    assert vertices == (28**3 + 2) // 3
    volume = ds.volume.sources["DNA"].node
    surface = ds.surface.sources["DNA"].node
    surface.inputs["Include"].default_value = False
    streams._refresh_scene(bpy.context.scene)
    assert len(channel.views) == 1 and len(reader.holder.data.vertices) == vertices
    surface.inputs["Include"].default_value = True
    surface.inputs["Scale Mode"].default_value = "Multiscale"
    streams._refresh_scene(bpy.context.scene)
    assert reader.last_budget == 1 << 19
    plans = {g.requests[0].node: g for g in channel.views.values()}
    assert plans[volume].plan is None and "RAM Limit" in plans[volume].error
    assert plans[surface].plan.level.stride == (2, 2, 2)
    assert volume.inputs["Scale Mode"].default_value == "Static Scale"
    assert surface.inputs["Scale Mode"].default_value == "Multiscale"
    volume.inputs["Include"].default_value = False
    streams._refresh_scene(bpy.context.scene)
    assert reader.last_budget == 1 << 20
    assert not channel.error and channel.shape == (28, 28, 28)


def test_different_crops_have_separate_plans(sources, monkeypatch):
    ds = micn.load(paired_model(24))
    reader = streams.stream_for_holder(ds.holder.object)
    channel, = reader.channels
    prefs = addon_preferences()
    monkeypatch.setattr(prefs, "ram_view", "AUTO")
    monkeypatch.setattr(prefs, "ram_slice_cube", False)
    projection = Matrix.Scale(.25, 4) @ reader.holder.matrix_world.inverted()
    monkeypatch.setattr(in_memory, "_viewport_projection", lambda _: projection)
    second = ds.surface.sources["DNA"].node
    second.inputs["Affine XT"].default_value -= 16.
    reader.refresh(interactive=False)
    assert len(channel.views) == 2
    assert len({g.plan.lo for g in channel.views.values()}) == 2
    assert channel.shape == (24, 24, 24)  # Shared delivery covers both clips.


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
            self.channels = [SimpleNamespace(views=range(count))]
            self.last_budget = 4096
            self.resident_bytes = lambda: size

    active = Reader(2, 1200)
    inactive = Reader(0, 120)
    budgets = {active: 4096, inactive: 0}
    from microscopynodes.io.reader_process import ReaderPool
    pool = ReaderPool()
    pool.reader = SimpleNamespace(buffer=SimpleNamespace(size=480), shapes=[(120,)])
    pool.inflight[active] = SimpleNamespace(indices=(0,))
    monkeypatch.setattr(streams, "pool", pool)
    streams._reserve(budgets)
    assert active.resident_per_view == (1200 + 120) // 2

    # A replacement has a separate registration but the same packed mesh.
    replacement = Reader(2, 1200)
    streams._reserve({replacement: 4096, inactive: 0})
    assert replacement.resident_per_view == (1200 + 120 + 480) // 2
    pool.reader.shapes = [(60,), (60,)]
    streams._reserve(budgets)
    assert active.resident_per_view == (1200 + 120 + 240) // 2
    pool.inflight.clear()
    streams._reserve(budgets)
    assert active.resident_per_view == replacement.resident_per_view
