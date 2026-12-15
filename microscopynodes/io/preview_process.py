"""One persistent reader per dataset. Only the Blender timer calls this client."""
import json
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

    def start(self, owner, plan, frame, limit):
        if self.active is not None:
            raise RuntimeError("Preview reader already busy")
        if self.process is None or self.process.poll() is not None:
            self.cancel()
            self._launch()
        level = plan.level
        job = dict(**level.source, name=level.name, lo=plan.lo, hi=plan.hi,
                   blocks=plan.blocks, frame=frame, limit=limit)
        self.request = memoryview(json.dumps(job).encode() + b"\n")
        self.header = bytearray()
        self.result = np.empty(tuple(b-a for a, b in zip(plan.lo, plan.hi)), dtype="f4", order="F")
        self.remaining = memoryview(self.result.T).cast("B")
        self.active = owner

    def poll(self):
        """Bound pipe work per tick, including when a large result is ready."""
        deadline = time.monotonic() + 0.004
        while time.monotonic() < deadline:
            if self.request:
                count = self.process.stdin.write(self.request)
                if not count:
                    return
                self.request = self.request[count:]
            elif self.header is not None:
                byte = self.process.stdout.read(1)
                if byte is None:
                    return
                if not byte or len(self.header) > 8192:
                    raise RuntimeError("Preview worker exited or sent an invalid response")
                if byte == b"\n":
                    if self.header != b"OK":
                        raise RuntimeError(json.loads(self.header))
                    self.header = None
                else:
                    self.header.extend(byte)
            else:
                count = self.process.stdout.readinto(self.remaining)
                if count is None:
                    return
                if not count:
                    raise RuntimeError("Preview worker exited during transfer")
                self.remaining = self.remaining[count:]
                if not self.remaining:
                    values = self.result
                    self.result = self.remaining = self.active = None
                    return values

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
        self.active = self.request = self.remaining = self.result = None
        self.reap()

    def reap(self):
        self.retired = [proc for proc in self.retired if proc.poll() is None]

    def close(self):
        self.cancel()
        for proc in self.retired:
            proc.wait(timeout=2)
        self.retired.clear()
