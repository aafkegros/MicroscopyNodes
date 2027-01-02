import time
from types import SimpleNamespace

import bpy
import numpy as np
import pytest
import tifffile

from microscopynodes.streaming.dataset import _scale_label
from microscopynodes.streaming.handlers import (
    _budgets, _channel_lines, _poll, pool, _refresh_scene, _streams, stop_streams,
)
from microscopynodes.ui.preferences import addon_preferences


def test_channel_lines():
    data = SimpleNamespace(affine_matrix=np.diag([0.1, 0.1, 0.5, 1]), unit=1e-6)
    level = SimpleNamespace(source={"path": "s1"}, step=(2, 2, 1))
    a, b = [SimpleNamespace(enabled=True, channel=SimpleNamespace(name=name, data=SimpleNamespace(source="one.tif")), scale_label=_scale_label(data, level))
            for name in ("DNA", "GFP")]
    for channel in (a, b):
        channel.loading_status = lambda c=channel, **kwargs: c.scale_label
    assert _channel_lines([a, b]) == "s1 · 0.2 × 0.2 × 0.5 µm"
    b.scale_label = _scale_label(data, SimpleNamespace(source={"path": "s1"}, step=(4, 4, 2)))
    assert _channel_lines([a, b]) == "DNA · s1 · 0.2 × 0.2 × 0.5 µm\nGFP · s1 · 0.4 × 0.4 × 1 µm"
    b.channel.data.source = "two.tif"
    assert _channel_lines([a, b]).splitlines() == [
        f"one.tif · {a.scale_label}", f"two.tif · {b.scale_label}"]
    a.scale_label = "culled"
    assert _channel_lines([a]) == "culled"


def test_dataset_shares_split_by_channel(monkeypatch):
    class Stream:
        def __init__(self, count):
            self.channels = [SimpleNamespace(visible=True, demand=i) for i in range(count)]

    monkeypatch.setattr(addon_preferences(), "ram_limit_mib", 8)
    one, two = Stream(1), Stream(2)
    assert _budgets([one, two]) == {one: 4 << 20, two: 2 << 20}
    two.channels[0].visible = False
    assert _budgets([one, two]) == {one: 4 << 20, two: 4 << 20}
    one.channels[0].visible = False
    assert _budgets([one, two]) == {one: 0, two: 8 << 20}


def load_files(scene, tmp_path):
    for i in range(10):
        path = tmp_path / f"stack{i}.tif"
        data = np.empty((3, 32, 64, 64), dtype="u1")
        data[0], data[1], data[2] = 100, i + 1, i + 51
        tifffile.imwrite(path, data, metadata={"axes": "TZYX"}, photometric="minisblack")
        scene.MiN_reload = None
        scene.MiN_input_file = str(path)
        for ch in scene.MiN_channelList:
            ch.volume = True
            ch.surface = ch.labelmask = False
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}


def test_ten_files_share_budget_and_worker(tmp_path, monkeypatch):
    scene = bpy.context.scene
    prefs = addon_preferences()
    monkeypatch.setattr(scene, "MiN_cache_option", "IN_RAM")
    monkeypatch.setattr(prefs, "ram_view", "NONE")
    monkeypatch.setattr(prefs, "ram_limit_mib", 1)
    scene.frame_set(0)
    try:
        load_files(scene, tmp_path)
        assert len(_streams) == 10
        assert all(s.last_budget == (1 << 20) // 10 for s in _streams)
        assert all(s.channels[0].shape == (32, 32, 16) for s in _streams)
        assert _channel_lines(_streams[0].channels) == "Final · t=0 · 2 × 2 × 2 µm"
        assert len({id(s.reader) for s in _streams}) == 1

        def request(stream, frame):
            channel, = stream.channels
            channel.plan(None, frame, stream.last_budget)
            channel.ready_at = 0.
            stream.pump()

        for stream in _streams:
            request(stream, 1)
        _refresh_scene(scene, budget_only=True)
        assert scene.MiN_ram_status.startswith("Showing · t=0 · ")
        assert "\nLoading target · t=1 · " in scene.MiN_ram_status
        process = pool.reader.process
        assert pool.owner is _streams[0] and len(pool.waiting) == 9
        request(_streams[1], 2)
        assert pool.owner is _streams[0]
        request(_streams[0], 2)
        assert list(pool.waiting)[-1] is _streams[0]
        deadline = time.monotonic() + 30
        while any(s.channels[0].pending for s in _streams):
            assert time.monotonic() < deadline
            for stream in _streams:
                stream.pump()
            time.sleep(.002)
        for i, stream in enumerate(_streams):
            channel, = stream.channels
            assert channel.key[0] == (2 if i < 2 else 1)
            assert channel.scale_label.startswith(f"t={channel.key[0]} · ")
            assert stream.holder.data.vertices[0].co.x == pytest.approx((i + (51 if i < 2 else 1)) / 100)
        assert pool.reader.buffer is None
        # Replacing one file must invalidate its old cache without taking
        # a second share or terminating the other nine files' reader.
        old = _streams[-1]
        assert scene.MiN_reload == old.holder
        scene.MiN_update_data = True
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        assert len(_streams) == 10 and old.registration not in pool.limits
        assert _streams[-1].holder == old.holder
        assert all(s.last_budget == (1 << 20) // 10 for s in _streams)
        removed = _streams[0]
        bpy.data.objects.remove(removed.holder, do_unlink=True)
        _refresh_scene(scene)
        assert len(_streams) == 9 and removed.registration not in pool.limits
        assert all(s.last_budget == (1 << 20) // 9 for s in _streams)
        prefs.ram_limit_mib = 45
        _refresh_scene(scene)
        assert all(s.channels[0].shape == (64, 64, 32) for s in _streams)
        assert pool.reader.process is process
        for stream in _streams:
            bpy.data.objects.remove(stream.holder, do_unlink=True)
        _refresh_scene(scene)
        assert not _streams and pool.reader.process is None
        assert stop_streams not in bpy.app.handlers.load_pre
    finally:
        stop_streams()
        scene.MiN_reload = None
    assert process.poll() is not None


def test_stream_survives_undo_redo(tmp_path):
    scene = bpy.context.scene
    path = tmp_path / "test.tif"
    tifffile.imwrite(path, np.ones((8, 32, 32), dtype="u1"),
                     metadata={"axes": "ZYX"}, photometric="minisblack")
    scene.MiN_reload = None
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_input_file = str(path)
    scene.MiN_channelList[0].volume = True
    try:
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        stream, = _streams
        bpy.ops.ed.undo_push(message="loaded")
        stream.holder.location.x += 1
        bpy.ops.ed.undo_push(message="moved")
        for operation in (bpy.ops.ed.undo, bpy.ops.ed.redo):
            assert operation() == {"FINISHED"}
            assert _poll() is not None
            assert stream.scene.MiN_ram_status == _channel_lines(stream.channels)
            assert stream.channels[0].key
            assert stream.channels[0].nodes[0].inputs["Holder"].default_value == stream.holder
        bpy.data.objects.remove(stream.holder, do_unlink=True)
        assert _poll() is None
    finally:
        stop_streams()


def test_restart_stopped_reader(tmp_path):
    scene = bpy.context.scene
    path = tmp_path / "restart.tif"
    tifffile.imwrite(path, np.ones((3, 8, 32, 32), dtype="u1"),
                     metadata={"axes": "TZYX"}, photometric="minisblack")
    scene.MiN_reload = None
    scene.MiN_cache_option = "IN_RAM"
    scene.MiN_input_file = str(path)
    scene.MiN_channelList[0].volume = True
    restart = bpy.ops.microscopynodes.restart_reader
    try:
        assert bpy.ops.microscopynodes.load() == {"FINISHED"}
        stream, = _streams
        channel, = stream.channels
        holder = stream.holder
        assert restart.poll()  # A stall may not look like a crash.
        pool.reader.restart()
        worker = pool.reader.process
        worker.kill()
        worker.wait(timeout=30)
        _poll()
        assert "Reader stopped" in scene.MiN_ram_status
        assert restart.poll()
        assert restart() == {"FINISHED"}
        assert restart.poll()
        _poll()
        assert "Reader stopped" not in scene.MiN_ram_status
        assert stream.holder == holder == scene.MiN_reload
        channel.plan(None, 1, stream.last_budget)
        deadline = time.monotonic() + 30
        while channel.pending:
            assert time.monotonic() < deadline
            stream.pump()
            time.sleep(.005)
        assert channel.key[0] == 1
        assert pool.reader.process is not worker
    finally:
        stop_streams()
    assert restart.poll()  # The packed holder can resume even after its session stops.


def test_worker_uses_standalone_python(monkeypatch, tmp_path):
    import sys
    from microscopynodes.streaming.reader_process import ReaderProcess

    python = tmp_path / "Scripts" / "python.exe"
    monkeypatch.setattr(sys, "executable", str(python))
    assert ReaderProcess._python() == python
