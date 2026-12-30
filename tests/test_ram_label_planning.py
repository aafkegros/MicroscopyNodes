"""Plan label deliveries without requiring the variable-size transfer protocol."""
from types import SimpleNamespace

import bpy
import dask.array as da
import numpy as np
import pytest
from mathutils import Matrix

import microscopynodes as micn
from microscopynodes.importing.preparation import ImportBatch, SourceImport
from microscopynodes.io.mesh_safety import (
    MeshSafety, MeshComplexityExceeded, MeshCancelled, MeshWorkspace, _boundaries, payload_bytes,
)
from microscopynodes.io.mesher import LabelMesher
from microscopynodes.streaming import handlers
from microscopynodes.streaming.dataset import StreamingDataset
from microscopynodes.streaming.multiscale import BlockCache, Level
from microscopynodes.streaming.reader_process import ReaderPool
from microscopynodes.streaming.reader_worker import extract_labels
from microscopynodes.ui.preferences import addon_preferences
from .test_dataset_state import sources


@pytest.fixture
def pool(monkeypatch, sources):
    pool = ReaderPool()
    monkeypatch.setattr(handlers, "pool", pool)
    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 128)
    return pool


def stream_for(labels, *, grid=False, dynamic=True, copies=1):
    source = micn.SourceModel.from_array(labels, axes_order="xyz")
    channels = [SourceImport.plan(source, slot=i, name=str(i), grid=grid, mesh_resolution=0)
                for i in range(copies)]
    batch = ImportBatch(name="Masks", channels=channels, dynamic_scale=dynamic)
    stream = StreamingDataset(bpy.context, batch)
    stream.holder = None
    stream.frame_start = stream.frame_end = 0
    stream.placement = Matrix.Identity(4)
    stream._recipes = [(c.binding_id, kind) for c in channels
                       for kind in (("volume", "surface", "labelmask") if grid else ("labelmask",))]
    stream.prepare_view()
    return stream


def test_products_and_holders(pool):
    labels = np.ones((8, 8, 8), "u2")
    mixed = stream_for(labels, grid=True, copies=2)
    other = stream_for(labels)
    assert handlers._demand(mixed) == 1
    assert handlers._demand(other) == 1
    budgets = handlers._budgets([mixed, other])
    assert budgets == {mixed: 64 << 20, other: 64 << 20}
    assert sum(sum(x.values()) for x in handlers._limits(budgets).values()) == 32 << 20
    for stream in (mixed, other):
        stream.refresh(budget=budgets[stream], defer=True)
    assert len(mixed._batch()[0]) == 1
    assert not other._batch()[0]
    job = pool.admit_mesh()
    assert job.client is mixed and len(job.consumers) == 2
    assert pool.admit_mesh() is None
    pool.finish_mesh(job)
    assert pool.admit_mesh().client is other


def test_distinct_settings_and_disabled_recipes(pool):
    stream = stream_for(np.ones((8, 8, 8), "u2"), copies=3)
    a, b, c = stream.channels
    b.channel.mesher = "zmesh"
    c.channel.mesh_resolution = 2
    stream.prepare_view()
    assert handlers._demand(stream) == 1
    stream.refresh(budget=32 << 20, defer=True)
    assert len(stream._pending_groups("label_mesh")) == 3
    stream._recipes = [(a.binding, "labelmask")]
    stream.prepare_view()
    assert handlers._demand(stream) == 1
    assert not b.enabled and not c.enabled


@pytest.mark.parametrize("backend", ["openvdb", "zmesh"])
def test_worker_limits_and_native_ids(pool, backend):
    bpy.utils.expose_bundled_modules()
    labels = np.full((16, 16, 16), 2**24 + 1, "u4")
    stream = stream_for(labels)
    channel, = stream.channels
    channel.channel.mesher = backend
    stream.prepare_view()
    stream.refresh(budget=labels.nbytes, defer=True)
    job = pool.admit_mesh()
    plan = channel.pending[2]
    assert plan.level is channel.static_level
    cache = BlockCache()
    result = extract_labels(plan, cache=cache, cache_limit=1 << 20, **job.arguments())
    assert np.all(result.oid == 2**24 + 1)
    assert cache.nbytes == labels.nbytes
    assert sum(a.nbytes for a in result) == payload_bytes(len(result.vertices), len(result.triangles),
                                                         len(result.quads))
    with pytest.raises(MeshComplexityExceeded, match="transfer"):
        extract_labels(plan, cache=cache, cache_limit=0, samples=labels, safety=MeshSafety(payload=1), **job.arguments())
    with pytest.raises(MeshCancelled):
        extract_labels(plan, cache=cache, cache_limit=0, cancelled=lambda: True, **job.arguments())
    assert not LabelMesher(backend).mesh(np.zeros_like(labels), safety=MeshSafety(payload=0)).oid.size


@pytest.mark.parametrize("backend", ["openvdb", "zmesh"])
def test_boundary_screen(backend):
    bpy.utils.expose_bundled_modules()
    compact = np.ones((32,)*3, "u2")
    checker = (np.indices(compact.shape).sum(0) % 2 + 1).astype("u2")
    check = lambda n: None
    assert _boundaries(compact, 64, check) == 6 * 32**2
    assert _boundaries(checker, 64, check) == 6 * 32**3
    assert _boundaries(np.array([1, 0, 2])[:, None, None], 1, check) == 12
    limits = MeshSafety(workspace=36 << 20)
    mesher = LabelMesher(backend)
    assert mesher.mesh(compact, safety=limits).oid.size
    with pytest.raises(MeshComplexityExceeded, match="surface"):
        mesher.mesh(checker, safety=limits)


@pytest.mark.parametrize("backend", ["openvdb", "zmesh"])
def test_default_safety_stops_fragmented_input_before_native_extraction(pool, backend):
    # Both products fit the same input allocation. Only the mesh needs to retry.
    indices = np.arange(96, dtype="u1")
    checker = ((indices[:, None, None] + indices[:, None] + indices) % 2) + 1
    stream = stream_for(checker, grid=True)
    grid, mask = stream.channels
    mask.channel.mesher = backend
    stream.prepare_view()
    stream.refresh(budget=checker.nbytes, defer=True)
    job = pool.admit_mesh()
    assert grid.pending[2].level is grid.static_level
    assert mask.pending[2].level is mask.static_level
    with pytest.raises(MeshComplexityExceeded, match="surface"):
        MeshWorkspace(MeshSafety(), checker, backend, None)
    pool.finish_mesh(job, exceeded=True)
    assert grid.pending[2].level is grid.static_level
    assert mask.pending[2].level.stride == (2,)*3


def test_pinned_failure_keeps_last_result_and_grid(pool):
    stream = stream_for(np.ones((8,)*3, "u1"), dynamic=False, grid=True)
    grid, mask = stream.channels
    mask.key = ("previous",)
    stream.refresh(budget=32 << 20, defer=True)
    job = pool.admit_mesh()
    pool.finish_mesh(job, exceeded=True)
    assert mask.key == ("previous",) and mask.pending is None
    assert "too complex" in mask.error
    assert stream._batch()[0][0][0] is grid
    stream.refresh(budget=32 << 20, defer=True)
    assert pool.admit_mesh() is None
    stream.refresh(budget=64 << 20, defer=True)
    assert pool.admit_mesh() is not None


def test_dynamic_retries_and_stale_generation(pool):
    stream = stream_for(np.ones((16,)*3, "u1"))
    channel, = stream.channels
    coarse = Level("coarse", da.ones((8,)*3, dtype="u1"), (2,)*3, (0,)*3, 512,
                   dict(channel.static_level.source, path="coarse"), axes="xyz")
    channel.levels.append(coarse)
    stream.refresh(budget=64 << 20, defer=True)
    job = pool.admit_mesh()
    assert channel.pending[2].level is channel.static_level
    pool.finish_mesh(job, exceeded=True)
    assert channel.pending[2].level is coarse
    stream.refresh(budget=64 << 20, defer=True)
    pool.finish_mesh(pool.admit_mesh(), exceeded=True)
    assert channel.pending[2].level.stride == (2,)*3
    stream.refresh(budget=64 << 20, defer=True)
    old = pool.admit_mesh()
    stream.refresh(budget=32 << 20, defer=True)
    assert not old.current
    pool.finish_mesh(old, exceeded=True)
    assert channel.pending[2].level is channel.static_level and not channel.rejected


def test_processing_and_old_results_do_not_reduce_input_budget(pool):
    labels = np.ones((16,)*3, "u1")
    stream = stream_for(labels, grid=True)
    stream.holder = micn.Dataset().holder.object
    grid, mask = stream.channels
    grid.scale = 42
    grid.values = np.zeros(1024, "f4")
    pool.tickets[stream] = SimpleNamespace(result=[grid.values], local={})
    assert handlers._demand(stream) == 1
    stream.refresh(budget=labels.nbytes, defer=True)
    assert grid.pending[2].level is grid.static_level
    assert mask.pending[2].level is mask.static_level
    stream.refresh(budget=labels.nbytes - 1, defer=True)
    assert grid.pending[2].level.stride == mask.pending[2].level.stride == (2,)*3


def test_staging_uses_live_include_and_visibility(pool):
    from microscopynodes.objects.channels import set_included

    labels = np.ones((8,)*3, "u1")
    ds = micn.add_labels(labels, channel_names=["Objects"])
    node = ds.labelmask.sources["Objects"].node
    stream = stream_for(labels)
    channel, = stream.channels
    stream._recipes = ()
    stream._staging_holder = ds.holder.object
    stream._pending_imports = {node: channel.binding}
    stream.prepare_view()
    request, = channel.requests
    assert request.node == node and request.visible
    set_included(ds.labelmask, node, False)
    bpy.context.view_layer.update()
    stream.prepare_view()
    assert not channel.enabled
    set_included(ds.labelmask, node, True)
    ds.labelmask.object.hide_viewport = True
    bpy.context.view_layer.update()
    stream.prepare_view()
    assert not channel.enabled


def test_temporary_reply_delays_admission_without_downsampling(pool):
    stream = stream_for(np.ones((16,)*3, "u1"))
    ticket = SimpleNamespace(result=[np.zeros(1 << 20, "u1")], local={})
    pool.tickets[stream] = ticket
    stream.refresh(budget=1 << 20, defer=True)
    assert pool.admit_mesh() is None
    pool.release_grid(stream)
    job = pool.admit_mesh()
    assert job.consumers[0][1][2].level is stream.channels[0].static_level
    pool.release(stream)
    assert not job.current and pool.admit_mesh() is None
    pool.finish_mesh(job)
    assert pool.mesh_job is None
