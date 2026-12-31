"""Variable-sized mesh transfers through a real isolated Python interpreter."""
from multiprocessing.shared_memory import SharedMemory
import time

import bpy
import numpy as np
import pytest
import tifffile

import microscopynodes as micn
from microscopynodes.io.mesh_safety import MeshCancelled, MeshComplexityExceeded
from microscopynodes.io.mesher import LabelMesher
from microscopynodes.streaming.multiscale import Level, plan_view
from microscopynodes.streaming.reader_process import ReaderProcess


@pytest.fixture
def reader():
    instance = ReaderProcess()
    try:
        yield instance
    finally:
        instance.close()


def wait(call):
    deadline = time.monotonic() + 30
    while (value := call()) is None:
        assert time.monotonic() < deadline
        time.sleep(.002)
    return value


def released(name):
    with pytest.raises(FileNotFoundError):
        SharedMemory(name=name, track=False)


def sample(tmp_path, local=True, *, empty=False):
    data = np.zeros((16, 8, 8), "u4")
    if not empty:
        data[:8] = 2**24 + 1
        data[8:] = 3
    if local:
        source = micn.SourceModel.from_array(data, axes_order="xyz")
    else:
        path = tmp_path / "labels.tif"
        tifffile.imwrite(path, data.T, metadata={"axes": "ZYX"}, photometric="minisblack")
        source = micn.SourceModel.from_file(path)
    return data, plan_view([Level.from_channel(source, source)], None, data.nbytes)


@pytest.mark.parametrize("backend", ["openvdb", "zmesh"])
@pytest.mark.parametrize("local", [True, False])
def test_mesh_roundtrip(reader, tmp_path, backend, local):
    data, plan = sample(tmp_path, local)
    reader.start_mesh(object(), plan, frame=0, backend=backend, detail=1 if backend == "openvdb" else 0)
    control = reader.buffer.name
    assert reader.cancel_offset == (data.nbytes if local else 0)
    wait(lambda: reader.poll() or reader.mesh.segment)
    segment = reader.mesh.segment.name
    size = reader.mesh.layout.size
    mesh = wait(reader.poll)
    assert sum(a.nbytes for a in mesh) == size
    assert set(mesh.oid) == {3, 2**24 + 1}
    bpy.utils.expose_bundled_modules()
    expected = LabelMesher(backend, int(backend == "openvdb")).mesh(data)
    for received, original in zip(mesh, expected, strict=True):
        assert received.flags.owndata
        np.testing.assert_array_equal(received, original)
    released(control)
    released(segment)


def test_empty_no_segment_and_reuse_after_error(reader, tmp_path):
    _, plan = sample(tmp_path, empty=True)
    reader.start_mesh(object(), plan, frame=0, backend="openvdb")
    wait(lambda: reader.poll() or reader.mesh.layout)
    assert reader.mesh.segment is None
    assert not any(a.size for a in wait(reader.poll))
    process = reader.process
    _, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh", payload_limit=8)
    with pytest.raises(MeshComplexityExceeded):
        wait(reader.poll)
    reader.start_mesh(object(), plan, frame=0, backend="unavailable")
    with pytest.raises(RuntimeError, match="Unknown label mesher"):
        wait(reader.poll)
    reader.start_mesh(object(), plan, frame=0, backend="openvdb")
    assert wait(reader.poll).quads.size
    assert reader.process is process


@pytest.mark.parametrize("stage", ["early", "offer", "granted"])
def test_cancel_and_drain(reader, tmp_path, stage):
    _, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh")
    process = reader.process
    names = [reader.buffer.name]
    if stage == "offer":
        # The worker may already be awaiting a decision when the view changes.
        time.sleep(.6)
        reader.configure({0: {0: 4096}})
    if stage == "granted":
        wait(lambda: reader.poll() or reader.mesh.segment)
        names.append(reader.mesh.segment.name)
    reader.supersede()
    wait(lambda: reader.drain() or None)
    for name in names:
        released(name)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh")
    assert wait(reader.poll).triangles.size
    assert reader.process is process


@pytest.mark.parametrize("late", [False, True])
def test_generation_checked_before_grant_and_completion(reader, tmp_path, late):
    _, plan = sample(tmp_path)
    current = late
    reader.start_mesh(object(), plan, frame=0, backend="zmesh", current=lambda: current)
    if late:
        wait(lambda: reader.poll() or reader.mesh.segment)
        current = False
    with pytest.raises(MeshCancelled):
        wait(reader.poll)
    assert reader.buffer is reader.mesh is None


@pytest.mark.parametrize("bad", [
    {"mesh": 999}, {"backend": "other"}, {"state": "done"},
    {"counts": dict(vertices=-1, triangles=0, quads=0, max_id=0)},
    {"counts": dict(vertices=True, triangles=0, quads=0, max_id=1)},
    {"counts": dict(vertices=2**31 - 1, triangles=3, quads=0, max_id=1)},
])
def test_malformed_offer_releases_control(reader, tmp_path, monkeypatch, bad):
    _, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh")
    name = reader.buffer.name
    receive = reader._mesh_reply
    monkeypatch.setattr(reader, "_mesh_reply", lambda msg: receive(msg | bad))
    with pytest.raises(ValueError):
        wait(reader.poll)
    assert reader.mesh is reader.buffer is reader.process is None
    released(name)


def test_close_with_granted_segment(reader, tmp_path):
    _, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend="openvdb")
    wait(lambda: reader.poll() or reader.mesh.segment)
    names = reader.buffer.name, reader.mesh.segment.name
    reader.close()
    for name in names:
        released(name)


def test_mesh_then_grid_same_reader(reader, tmp_path):
    data, plan = sample(tmp_path, local=False)
    reader.start_mesh(object(), plan, frame=0, backend="openvdb", limit=data.nbytes)
    process = reader.process
    wait(lambda: reader.poll() or reader.mesh.segment)
    assert reader.buffer.buf[reader.cancel_offset + 1] > 1  # At least one decoded batch.
    mesh = wait(reader.poll)
    assert mesh.oid.max() == 2**24 + 1
    reader.start(object(), [(plan, 0, data.nbytes)])
    grid, = wait(reader.poll)
    assert reader.process is process
    np.testing.assert_array_equal(grid, data.astype("f4"))


def test_remote_permission_checked_before_launch(reader, tmp_path, monkeypatch):
    from microscopynodes.io.readers import zarr
    _, plan = sample(tmp_path)
    monkeypatch.setattr(zarr, "online_access", lambda: False)
    plan.level.source["source"] = "https://example.invalid/labels.zarr"
    with pytest.raises(RuntimeError, match="offline"):
        reader.start_mesh(object(), plan, frame=0, backend="zmesh")
    assert reader.process is reader.buffer is None


def test_grid_reuses_native_blocks_after_meshing(reader, tmp_path, monkeypatch):
    from microscopynodes.streaming import handlers
    from .test_ram_baseline import start_probe

    monkeypatch.setattr(handlers.pool, "reader", reader)
    metrics, _ = start_probe(monkeypatch, tmp_path, [])
    data, plan = sample(tmp_path, local=False)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh", limit=data.nbytes)
    wait(reader.poll)
    reader.start(object(), [(plan, 0, data.nbytes)])
    wait(reader.poll)
    assert metrics["hits"] == len(plan.blocks)
    assert metrics["fetches"] == 0


def test_discarding_stuck_mesh_releases_grant(reader, tmp_path):
    _, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend="openvdb")
    wait(lambda: reader.poll() or reader.mesh.segment)
    names = reader.buffer.name, reader.mesh.segment.name
    reader.supersede()
    reader.discard_until = time.monotonic() - 1
    assert reader.drain()
    assert reader.process is None
    for name in names:
        released(name)


def test_unavailable_native_library_isolated_to_one_job(reader, tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from microscopynodes.streaming import reader_process

    # Simulate a missing wheel in the child without changing the environment.
    def launch(command, **kwargs):
        python, isolated, *args = command
        probe = ("import sys, runpy; sys.modules['zmesh'] = None; sys.argv.pop(0); "
                 "runpy.run_path(sys.argv[0], run_name='__main__')")
        return subprocess.Popen([python, isolated, "-c", probe, *args], **kwargs)

    monkeypatch.setattr(reader_process, "subprocess", SimpleNamespace(
        Popen=launch, PIPE=subprocess.PIPE, CREATE_NO_WINDOW=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    data, plan = sample(tmp_path, local=False)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh")
    process = reader.process
    with pytest.raises(RuntimeError, match="zmesh"):
        wait(reader.poll)
    reader.start_mesh(object(), plan, frame=0, backend="openvdb")
    assert wait(reader.poll).quads.size
    reader.start(object(), [(plan, 0, data.nbytes)])
    grid, = wait(reader.poll)
    np.testing.assert_array_equal(grid, data.astype("f4"))
    assert reader.process is process


@pytest.mark.parametrize("backend,parameters", [
    ("openvdb", {"adaptivity": .16}),
    ("zmesh", {"reduction_factor": 3, "max_error": .5}),
])
def test_literal_worker_arguments(reader, tmp_path, backend, parameters):
    data, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend=backend, parameters=parameters)
    actual = wait(reader.poll)
    bpy.utils.expose_bundled_modules()
    expected = LabelMesher(backend, **parameters).mesh(data)
    for received, original in zip(actual, expected, strict=True):
        np.testing.assert_array_equal(received, original)


def test_mesh_timeout_only_when_no_progress(reader, tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "_send", lambda: None)  # Keep the worker idle for this clock check.
    _, plan = sample(tmp_path)
    reader.start_mesh(object(), plan, frame=0, backend="zmesh")
    # Simulate another completed batch after a long download.
    reader.buffer.buf[reader.cancel_offset + 1] = 2
    reader.mesh.deadline = 0
    reader.poll()
    assert not reader.timed_out(0)
    reader.last_batch_at -= 121
    with pytest.raises(TimeoutError, match="meshing labels"):
        reader.poll()


def test_modal_timeout_checks_latest_batch(reader):
    from types import SimpleNamespace
    from microscopynodes.ui.operators import TifLoadOperator

    def poll(context):
        reader.last_batch_at = time.monotonic()
        return False

    job = SimpleNamespace(stream=SimpleNamespace(reader=reader), worker=None, poll=poll,
                          request=SimpleNamespace(scene=bpy.context.scene))
    operator = SimpleNamespace(job=job, load_deadline=0, _failed=lambda context, error: error)
    event = SimpleNamespace(type="TIMER")
    assert TifLoadOperator.modal(operator, bpy.context, event) == {"RUNNING_MODAL"}
    job.poll = lambda context: False
    reader.last_batch_at -= 121
    assert isinstance(TifLoadOperator.modal(operator, bpy.context, event), TimeoutError)
