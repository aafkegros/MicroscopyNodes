"""One persistent reader per dataset. Only the Blender timer calls this client."""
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

    def _launch(self):
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        python = Path(sys.prefix) / "bin" / ("python.exe" if os.name == "nt" else f"python{version}")
        wheels = dict.fromkeys(str(Path(m.__file__).resolve().parents[1]) for m in (dask, zarr))
        script = Path(__file__).with_name("preview_worker.py")
        self.process = subprocess.Popen(
            [str(python), "-I", str(script), *wheels],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        os.set_blocking(self.process.stdin.fileno(), False)
        os.set_blocking(self.process.stdout.fileno(), False)

    def start(self, owner, reads, *, ready_at=0.):
        """Allocate one result buffer for the entire view. Only Blender unlinks it."""
        if self.buffer is not None:
            raise RuntimeError("Preview reader already busy")
        if self.process is None or self.process.poll() is not None:
            self.cancel()
            self._launch()
        jobs = []
        self.shapes = []
        for plan, frame, limit in reads:
            level = plan.level
            shape = tuple(b-a for a, b in zip(plan.lo, plan.hi))
            self.shapes.append(shape)
            jobs.append(dict(**level.source, name=level.name, lo=plan.lo, hi=plan.hi,
                             blocks=plan.blocks, frame=frame, limit=limit, batch_size=plan.batch_size))
        size = sum(prod(shape) for shape in self.shapes) * np.dtype("f4").itemsize
        # Independently launched interpreters must not race to unlink the segment.
        # Reserve one byte after the float arrays for cooperative cancellation.
        self.buffer = SharedMemory(create=True, size=size + 1, track=False)
        self.cancel_offset = size
        self.buffer.buf[size] = 0
        atexit.register(self._release)
        try:
            batch = {"buffer": self.buffer.name, "jobs": jobs,
                     "ready_at": ready_at, "cancel_offset": size}
            self.request = memoryview(json.dumps(batch).encode() + b"\n")
            self.header = bytearray()
            self.active = owner
            self._send()
        except Exception:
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
        results = []
        offset = 0
        for shape in self.shapes:
            array = np.ndarray(shape, dtype="f4", buffer=self.buffer.buf, offset=offset, order="F")
            results.append(array.copy(order="F"))
            offset += array.nbytes
        return results

    def _send(self):
        count = self.process.stdin.write(self.request)
        if count:
            self.request = self.request[count:]

    def supersede(self):
        """Stop the obsolete batch without losing the worker's open arrays or LRU."""
        if self.active is not None:
            self.buffer.buf[self.cancel_offset] = 1
            self.active = None
            self.discard_until = time.monotonic() + 1.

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
                    raise RuntimeError("Preview worker exited or sent an invalid response")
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
        except Exception:
            self.cancel()
            raise

    def cancel(self):
        # A blocked HTTP request cannot be interrupted by a Dask callback.
        # Discard its entire pipe so a late reply can never reach the next view.
        if self.process is not None:
            if self.process.poll() is None:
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
