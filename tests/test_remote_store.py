"""Remote Zarr scheduling without depending on an external server."""
import asyncio
from collections import Counter

import aiohttp
import pytest
from zarr.storage import FsspecStore

from microscopynodes.io.readers import remote
from microscopynodes.streaming.reader_worker import worker_limit


@pytest.mark.parametrize("cpus,limit", [(None, 4), (2, 8), (4, 16), (8, 32), (32, 32)])
def test_shared_request_limit(monkeypatch, cpus, limit):
    monkeypatch.setattr(remote.os, "process_cpu_count", lambda: cpus)
    assert worker_limit([{"source": "https://example.invalid/x.zarr"}]) == limit
    assert worker_limit([{"source": "local.zarr"}]) == 4
    peak = active = 0

    async def get(self, key, prototype, byte_range=None):
        nonlocal peak, active
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(.002)
        active -= 1
        return key, byte_range

    async def read():
        stores = [remote.RemoteStore.from_url(f"https://example.invalid/{i}.zarr", read_only=True)
                  for i in range(2)]
        requests = [(str(i), i) for i in range(64)]
        results = await asyncio.gather(*(s.get_partial_values(None, requests) for s in stores))
        assert results == [requests, requests]

    monkeypatch.setattr(FsspecStore, "get", get)
    asyncio.run(read())
    assert peak == limit


def test_retries_are_per_key(monkeypatch):
    counts = Counter()

    async def get(self, key, prototype, byte_range=None):
        counts[key] += 1
        if key == "slow" and counts[key] == 1:
            await asyncio.sleep(5)
        if key == "lost":
            raise ConnectionResetError()
        if key == "missing":
            return None
        if key == "forbidden":
            raise aiohttp.ClientResponseError(None, (), status=403)
        if key == "busy" and counts[key] == 1:
            raise aiohttp.ClientResponseError(None, (), status=503)
        if key == "cancel":
            raise asyncio.CancelledError
        return key

    async def read():
        store = remote.RemoteStore.from_url("https://example.invalid/a.zarr", read_only=True)
        keys = ["ready", "slow", "missing", "busy"]
        assert await asyncio.gather(*(store.get(k, None) for k in keys)) == ["ready", "slow", None, "busy"]
        with pytest.raises(ConnectionResetError):
            await store.get("lost", None)
        with pytest.raises(aiohttp.ClientResponseError):
            await store.get("forbidden", None)
        with pytest.raises(asyncio.CancelledError):
            await store.get("cancel", None)

    monkeypatch.setattr(FsspecStore, "get", get)
    monkeypatch.setattr(remote, "REQUEST_TIMEOUT", .01)
    asyncio.run(read())
    assert counts == dict(ready=1, slow=2, missing=1, busy=2, lost=3, forbidden=1, cancel=1)


def test_grouped_volume_and_labels_share_cached_blocks(tmp_path, monkeypatch):
    import numpy as np
    import zarr
    from microscopynodes.io.readers.zarr import ZarrLoader
    from microscopynodes.streaming.multiscale import BlockCache, Level, plan_view

    # A local fsspec store exercises the remote adapter without network access.
    path = tmp_path / "thin.zarr"
    data = np.arange(2*17*33*35, dtype="u2").reshape(2, 17, 33, 35)
    group = zarr.open_group(path, mode="w", zarr_format=2)
    group.create_array("s0", data=data, chunks=(2, 1, 32, 32))
    store = remote.RemoteStore.from_url(path.as_uri(), read_only=True)
    group = zarr.open_group(store, mode="r")
    loader = ZarrLoader()
    monkeypatch.setattr(loader, "open_zarr", lambda source: group)
    array = loader.open_array("https://example.invalid/thin.zarr", "s0", axes_order="czyx")
    assert array.chunksize == (2, 8, 32, 32)
    assert array.chunks[1] == (8, 8, 1)
    cache = BlockCache()

    def read(channel):
        level = Level("s0", array, (1.,)*3, (0.,)*3, 32768, source={"channel": channel}, axes="czyx")
        plan = plan_view([level], None, 1 << 20)
        return plan.read(0, cache, 1 << 20, labels=bool(channel), workers=4)

    volume = read(0)
    assert volume.dtype == np.float32
    np.testing.assert_array_equal(volume, data[0].T)
    assert cache.nbytes == data.nbytes

    async def unexpected(*args, **kwargs):
        pytest.fail("Label delivery re-read a cached block")

    monkeypatch.setattr(remote.RemoteStore, "get", unexpected)
    labels = read(1)
    assert labels.dtype == data.dtype
    np.testing.assert_array_equal(labels, data[1].T)
