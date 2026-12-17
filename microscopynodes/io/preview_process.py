"""One persistent Dask reader shared by the RAM previews. Only the Blender timer calls this client."""
import atexit
import json
from math import prod
from multiprocessing.shared_memory import SharedMemory
import os
from pathlib import Path
import subprocess
import sys
import time

import dask
import numpy as np
import zarr


class PreviewProcess:
    def __init__(self):
        self.process = None
        self.active = None
        self.retired = []
        self.discard_until = None
        self.buffer = None
        self.request = None
        self.failed = False

    @property
    def stopped(self):
        return self.failed or (self.process is not None and self.process.poll() is not None)

    def restart(self):
        self.cancel()
        self.failed = True
        self._launch()
        self.failed = False

    @staticmethod
    def _python():
        # In standalone bpy (including Windows virtualenvs) Python is already the host.
        python = Path(sys.executable)
        if not python.stem.lower().startswith("python"):
            version = f"{sys.version_info.major}.{sys.version_info.minor}"
            python = Path(sys.prefix) / "bin" / ("python.exe" if os.name == "nt" else f"python{version}")
        return python

    def _launch(self):
        wheels = dict.fromkeys(str(Path(m.__file__).resolve().parents[1]) for m in (dask, zarr))
        script = Path(__file__).with_name("preview_worker.py")
        self.process = subprocess.Popen(
            [str(self._python()), "-I", str(script), *wheels],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        os.set_blocking(self.process.stdin.fileno(), False)
        os.set_blocking(self.process.stdout.fileno(), False)

    def configure(self, limits):
        """Trim caches and drop closed datasets, even if no more reads arrive.

        Control lines have no reply. Queue after any partially written job
        so a full pipe never blocks the Blender timer.
        """
        if self.process is None or self.process.poll() is not None:
            return
        command = json.dumps({"limits": limits}).encode() + b"\n"
        self.request = memoryview(bytes(self.request or b"") + command)
        self.flush_controls()

    def flush_controls(self):
        if self.request:
            try:
                self._send()
            except OSError:
                # The worker may have exited between poll and write. A pending
                # view will open a fresh pipe on the next pump.
                self.cancel()

    def start(self, owner, reads, *, ready_at=0., dataset=0):
        """Allocate one result buffer for the entire view. Only Blender unlinks it."""
        jobs = []
        self.shapes = []
        for plan, frame, limit in reads:
            level = plan.level
            shape = tuple(b-a for a, b in zip(plan.lo, plan.hi))
            self.shapes.append(shape)
            jobs.append(dict(**level.source, name=level.name, lo=plan.lo, hi=plan.hi,
                             blocks=plan.blocks, frame=frame, limit=limit, batch_size=plan.batch_size))
        size = sum(prod(shape) for shape in self.shapes) * np.dtype("f4").itemsize
        self._submit(owner, size, dict(dataset=dataset, jobs=jobs, ready_at=ready_at))

    def start_histogram(self, channel, values, lower, bins):
        # Reuse the input mapping for the small output after counting.
        size = max(values.nbytes, bins * 8)
        self._submit(channel, size, dict(histogram=bins, count=values.size, lower=lower), values)

    def _submit(self, owner, size, batch, values=None):
        if self.buffer is not None:
            raise RuntimeError("Preview reader already busy")
        if self.process is None or self.process.poll() is not None:
            self.restart()
        # Independently launched interpreters must not race to unlink the segment.
        # Separate flags so the worker cannot overwrite an early cancellation.
        self.buffer = SharedMemory(create=True, size=size + 2, track=False)
        self.cancel_offset = size
        self.buffer.buf[size:size + 2] = b"\x00\x00"
        atexit.register(self._release)
        try:
            self.bins = batch.get("histogram")
            if values is not None:
                self.buffer.buf[:values.nbytes] = memoryview(values).cast("B")
            batch.update(buffer=self.buffer.name, cancel_offset=size)
            self.request = memoryview(bytes(self.request or b"") + json.dumps(batch).encode() + b"\n")
            self.header = bytearray()
            self.active = owner
            self._send()
        except Exception as error:
            self.failed |= isinstance(error, ConnectionError)
            self.cancel()
            raise

    def _release(self):
        if self.buffer is not None:
            atexit.unregister(self._release)
            self.buffer.unlink()
            self.buffer.close()
            self.buffer = None

    def _results(self):
        # Detach each array before closing the mapping. Channel normalization
        # mutates these arrays and the holder may retain them until the commit.
        if self.bins:
            return np.ndarray(self.bins, dtype="i8", buffer=self.buffer.buf).copy()
        results = []
        offset = 0
        for shape in self.shapes:
            array = np.ndarray(shape, dtype="f4", buffer=self.buffer.buf, offset=offset, order="F")
            results.append(array.copy(order="F"))
            offset += array.nbytes
        return results

    def _send(self):
        try:
            count = self.process.stdin.write(self.request)
        except BlockingIOError:
            return
        if count:
            self.request = self.request[count:]

    def supersede(self):
        """Stop the obsolete batch without losing the worker's open arrays or LRU."""
        if self.active is not None:
            self.buffer.buf[self.cancel_offset] = 1
            self.active = None
            # Cold imports can take longer than the timeout for a blocked read.
            started = self.buffer.buf[self.cancel_offset + 1]
            self.discard_until = time.monotonic() + (1. if started else 15.)

    def drain(self):
        """Consume the stale reply before reusing its pipe. Never wait on Blender."""
        if self.discard_until is not None:
            if time.monotonic() >= self.discard_until:
                self.cancel()
            else:
                try:
                    self.poll()
                except OSError:
                    self.cancel()
        return self.discard_until is None

    def poll(self):
        """Pipes carry only the request and a completion or error line."""
        try:
            deadline = time.monotonic() + 0.004
            while time.monotonic() < deadline:
                if self.request:
                    self._send()
                    return
                chunk = self.process.stdout.read(8192)
                if chunk is None:
                    return
                self.header.extend(chunk)
                if not chunk or len(self.header) > 16384:
                    if self.discard_until is not None:
                        self.cancel()
                        return
                    if not chunk:
                        raise ConnectionError("Preview worker exited during a read")
                    raise RuntimeError("Preview worker sent an invalid response")
                if self.header.endswith(b"\n"):
                    if self.discard_until is not None:
                        self._release()
                        self.discard_until = None
                        return
                    if self.header != b"OK\n":
                        raise RuntimeError(json.loads(self.header))
                    results = self._results()
                    self._release()
                    self.active = None
                    return results
        except Exception as error:
            self.failed |= isinstance(error, ConnectionError)
            self.cancel()
            raise

    def cancel(self):
        # A blocked HTTP request cannot be interrupted by a Dask callback.
        # Discard its entire pipe so a late reply can never reach the next view.
        if self.process is not None:
            if self.process.poll() is not None:
                self.failed = True
            else:
                self.process.kill()
            self.process.stdin.close()
            self.process.stdout.close()
            self.retired.append(self.process)
            self.process = None
        self.active = self.request = self.discard_until = None
        self._release()
        self.reap()

    def reap(self):
        self.retired = [proc for proc in self.retired if proc.poll() is None]

    def close(self):
        self.cancel()
        for proc in self.retired:
            proc.wait(timeout=2)
        self.retired.clear()
        self.failed = False


class PreviewPool:
    """FIFO access to a single worker. Queued views own no shared memory."""

    def __init__(self):
        self.reader = PreviewProcess()
        self.waiting = {}
        self.owner = None
        self.limits = {}

    def configure(self, limits):
        if limits != self.limits:
            self.limits = limits
            self.reader.configure(limits)

    def read_initial(self, client, reads):
        """Use the shared parallel reader before committing a replacement holder."""
        if self.owner is not None:
            self.release(self.owner)  # Its pending view resumes on the next timer tick.
        while not self.reader.drain():
            time.sleep(.002)
        self.reader.start(client, reads, dataset=client.registration)
        deadline = time.monotonic() + 120
        while (result := self.reader.poll()) is None:
            if time.monotonic() >= deadline:
                self.reader.cancel()
                raise TimeoutError("Timed out reading the initial preview")
            time.sleep(.002)
        return result

    def acquire(self, client):
        if self.owner is client:
            return True
        self.waiting[client] = None
        if self.owner is not None or next(iter(self.waiting)) is not client:
            return False
        if not self.reader.drain():
            return False
        del self.waiting[client]
        self.owner = client
        return True

    def release(self, client):
        self.waiting.pop(client, None)
        if self.owner is client:
            self.reader.supersede()
            self.owner = None

    def tick(self):
        self.reader.reap()
        if self.owner is None and self.reader.drain():
            self.reader.flush_controls()

    def close(self):
        self.waiting.clear()
        self.owner = None
        self.limits = {}
        self.reader.close()
