"""Actual backing reads, separate dense outputs and per-client cancellation."""
import time

import bpy
import dask.array as da
from dask import delayed
import numpy as np
import pytest
import zarr

import microscopynodes as micn
from microscopynodes.streaming import handlers
from microscopynodes.streaming.multiscale import BlockCache, Level, plan_view, read_plans
from .test_ram_baseline import crop, image, start_probe, verify


def load_one(path, channel=0):
    model = micn.DatasetModel.from_file(path, resolution=0)
    model.channels = [model.channels[channel]]
    model.channels[0].viz.volume = True
    model.channels[0].viz.surface = model.channels[0].viz.labelmask = False
    return handlers.stream_for_holder(micn.Dataset(model).holder.object)


def request(stream, x):
    channel, = stream.channels
    channel.plan(crop(x), 0, stream.last_budget)
    channel.ready_at = 0
    handlers.pool.queue(stream, *stream._batch())
    return channel


def finish(stream):
    deadline = time.monotonic() + 30
    while not stream.pump():
        assert time.monotonic() < deadline
        time.sleep(.005)


@pytest.mark.parametrize("channel,offset", [(0, 0), (1, 8)])
def test_cross_holder_one_transfer(image, channel, offset, tmp_path, monkeypatch):
    first, second = load_one(image), load_one(image, channel)
    metrics, requested = start_probe(monkeypatch, tmp_path, [first, second])
    for reader, x in [(first, 0), (second, offset)]:
        requested[request(reader, x)] = (x, 0, 0)
    first.pump(interactive=False)
    assert metrics["assembled"] == 2  # both clients in the same transfer
    second.pump(interactive=False)
    assert metrics["fetches"] == (3 if offset else 2)
    assert metrics["0/0.0.0.1"] == 1
    assert metrics["stale"] == 0
    reference = zarr.open_group(image, mode="r")
    for reader in (first, second):
        verify(reader, requested, reference)
    assert not handlers.pool.tickets


@pytest.mark.parametrize("cancel", [True, False])
def test_late_waiter_survives_owner_release(image, tmp_path, monkeypatch, cancel):
    first, second = load_one(image), load_one(image)
    pool = handlers.pool
    metrics, requested = start_probe(monkeypatch, tmp_path, [first, second])
    original = request(first, 0)
    requested[original] = (0, 0, 0)
    assert not first.pump()
    transfer = pool.reader.buffer.name
    requested[request(second, 0)] = (0, 0, 0)
    assert set(pool.inflight) == {first, second}
    if cancel:
        pool.release(first)
        assert pool.owner is second and pool.reader.buffer.name == transfer
    else:
        finish(first)
    finish(second)
    assert metrics["assembled"] == 1 and metrics["fetches"] == 2
    assert metrics["deliveries"] == (1 if cancel else 2)
    reference = zarr.open_group(image, mode="r")
    verify(second, requested, reference)
    if cancel:
        assert original.shape == (24, 4, 3)
    else:
        verify(first, requested, reference)
    assert not pool.tickets and pool.reader.buffer is None


def test_failed_read_isolated_to_its_holder(image):
    first, second = load_one(image), load_one(image)
    pool = handlers.pool
    request(first, 0)
    channel = request(second, 8)
    # Simulate one stale source path in an otherwise valid worker transfer.
    pool.tickets[first].reads[0][0].level.source["path"] = "missing"
    with pytest.raises(RuntimeError):
        first.pump(interactive=False)
    second.pump(interactive=False)
    verify(second, {channel: (8, 0, 0)}, zarr.open_group(image, mode="r"))
    assert not pool.tickets


def test_reload_rechecks_chunk_revision(image):
    reader = load_one(image)
    ds = micn.Dataset.from_holder(reader.holder)
    before = len(reader.holder.data.vertices)
    store = zarr.open_group(image, mode="r+")
    # Change an existing payload without recreating the array or its directory.
    store["0"][0, :, :, :8] = 0
    model = micn.DatasetModel.from_file(image, resolution=0)
    model.channels = model.channels[:1]
    ds.update(model)
    updated = handlers.stream_for_holder(reader.holder)
    assert updated.registration != reader.registration
    assert len(reader.holder.data.vertices) == before
    packed = np.empty(3 * before, dtype="f4")
    reader.holder.data.vertices.foreach_get("co", packed)
    assert np.all(packed[:8] == 0) and packed[8] > 0


def test_one_native_block_for_two_frames_channels_and_strides():
    fetched = []
    raw = np.arange(2*2*3*4*9, dtype="u2").reshape(2, 2, 3, 4, 9)

    @delayed
    def pixels():
        fetched.append(True)
        return raw

    image = da.from_delayed(pixels(), shape=raw.shape, dtype=raw.dtype)
    cache = BlockCache()
    reads = []
    for channel, stride in [(0, (1, 1, 1)), (1, (2, 3, 2))]:
        level = Level("native", image, (1,)*3, (0,)*3, raw.nbytes,
                      {"channel": channel}, stride=stride, axes="tczyx")
        plan = plan_view([level], None, 1 << 20)
        plan.batch_size = 1
        reads.append((plan, channel, cache, raw.nbytes, np.zeros(plan.hi, dtype="f4")))
    assert read_plans(reads)
    assert fetched == [True] and cache.nbytes == raw.nbytes
    np.testing.assert_array_equal(reads[0][-1], raw[0, 0].T)
    np.testing.assert_array_equal(reads[1][-1], raw[1, 1].T[::2, ::3, ::2])
    cache.trim(0)
    assert cache.nbytes == 0


def test_local_reads_share_only_same_backing_array(image):
    calls = []

    def data(label):
        @delayed
        def pixels():
            calls.append(label)
            return np.arange(128, dtype="f4").reshape((2, 4, 4, 4))

        return da.from_delayed(pixels(), shape=(2, 4, 4, 4), dtype="f4")

    shared = data("shared")
    bpy.context.scene.frame_set(0)
    datasets = [micn.add_image(array, axes_order="tzyx") for array in (shared, shared, data("other"))]
    calls.clear()
    bpy.context.scene.frame_set(1)
    assert sorted(calls) == ["other", "shared"]
    for ds in datasets:
        channel, = handlers.stream_for_holder(ds.holder.object).channels
        assert channel.key[0] == 1
        assert ds.holder.object.data.vertices[0].co.x == pytest.approx(64 / 63)
