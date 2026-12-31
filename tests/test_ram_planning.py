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
    ds = micn.Dataset(paired_model(56))
    reader = handlers.stream_for_holder(ds.holder.object)
    assert len(reader.channels) == 1 and reader.last_budget == 1 << 20
    vertices = len(reader.holder.data.vertices)
    assert vertices == (56**3 + 2) // 3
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
    assert not plans[volume].key and "Streaming Data Budget" in plans[volume].error
    assert tuple(surface.inputs["Voxel Size"].default_value) == (2, 2, 2)
    assert surface.inputs["Size X"].default_value == 28
    assert volume.inputs["Scale Mode"].default_value == "Static Scale"
    assert surface.inputs["Scale Mode"].default_value == "Multiscale"
    ds.volume.channels["DNA"].inputs["Include"].value = False
    handlers._refresh_scene(bpy.context.scene)
    assert reader.last_budget == 1 << 20
    channel, = reader.channels
    assert not channel.error and channel.shape == (56, 56, 56)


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


@pytest.mark.parametrize("dtype", ["u1", "u2", "f4", "f8"])
def test_native_sample_size_is_inclusive(dtype):
    data = da.ones((2, 16, 16, 16), chunks=(2, 16, 16, 16), dtype=dtype)
    level = Level("fine", data, (1,)*3, (0,)*3, data.nbytes)
    # The source chunk spans two frames. Only the requested frame counts.
    size = 16**3 * np.dtype(dtype).itemsize
    assert plan_view([level], None, size).level is level
    with pytest.raises(ViewBudgetExceeded, match="Streaming Data Budget"):
        plan_view([level], None, size - 1)
    assert plan_dynamic([level], None, size - 1).level.stride == (2,)*3


def test_half_gib_budget_fits_two_512_cubed_uint16_channels():
    data = da.zeros((1, 512, 512, 512), chunks=(1, 128, 128, 128), dtype="u2")
    level = Level("fine", data, (1,)*3, (0,)*3, 128**3 * 2)
    assert plan_dynamic([level], None, (512 << 20) // 2).level is level


def test_oblique_block_culling_matches_individual_planes():
    from itertools import product
    from microscopynodes.streaming.multiscale import Frustum

    level = Level("ragged", da.zeros((1, 123, 81, 41), chunks=(1, 17, 15, 1), dtype="u2"),
                  (1.,)*3, (0.,)*3, 510)
    clip = np.array([[.02, 0, .015, -1.6], [0, .025, 0, -1.2],
                     [-.015, 0, .02, .25], [0, 0, 0, 1]])
    view = Frustum([clip, np.diag([.01, .02, .04, 1.])])
    expected = []
    for block in product(*(range(len(e)-1) for e in level.edges)):
        lo, hi = (np.array([edge[i+d] for edge, i in zip(level.edges, block)]) for d in (0, 1))
        if view.classify(lo, hi) >= 0:
            expected.append(block)
    plan = plan_view([level], view, 1 << 20)
    assert plan.blocks == tuple(expected)
    assert plan.lo == tuple(e[min(axis)] for e, axis in zip(level.edges, zip(*expected)))
    assert plan.hi == tuple(e[max(axis)+1] for e, axis in zip(level.edges, zip(*expected)))
