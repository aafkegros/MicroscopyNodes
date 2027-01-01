"""Bound Zarr store reads across Dask threads, channels and open datasets."""
import asyncio
from functools import lru_cache
import os

import aiohttp
from zarr.storage import FsspecStore

REQUEST_TIMEOUT = 10
RETRIES = 2


def remote_limit():
    """Allow overlapping network waits without starting 32 workers on small hosts."""
    return min(32, 4 * (os.process_cpu_count() or 1))


@lru_cache(maxsize=4)
def _gate(loop):
    # All synchronous Zarr arrays in the reader share one asyncio loop.
    # A semaphore cannot be carried across loops or serialized into a Dask graph.
    return asyncio.Semaphore(remote_limit())


def _transient(error):
    if isinstance(error, aiohttp.ClientResponseError):
        return error.status in (408, 429, 500, 502, 503, 504)
    if isinstance(error, aiohttp.ClientSSLError):
        return False
    return isinstance(error, (TimeoutError, ConnectionError, aiohttp.ClientConnectionError,
                              aiohttp.ClientPayloadError))


class RemoteStore(FsspecStore):
    """Retry a failed object or byte range independently of the rest of the block."""

    async def get(self, key, prototype, byte_range=None):
        for attempt in range(RETRIES + 1):
            try:
                async with _gate(asyncio.get_running_loop()):
                    # Waiting for a free slot does not count as a network stall.
                    async with asyncio.timeout(REQUEST_TIMEOUT):
                        return await super().get(key, prototype, byte_range)
            except Exception as error:
                if attempt == RETRIES or not _transient(error):
                    raise
                await asyncio.sleep(.25 * 2**attempt)

    async def get_partial_values(self, prototype, key_ranges):
        # The fsspec bulk path bypasses get() and its per-request limit.
        return await asyncio.gather(*(self.get(key, prototype, span) for key, span in key_ranges))
