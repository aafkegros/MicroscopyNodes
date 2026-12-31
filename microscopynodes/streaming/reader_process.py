"""One persistent Dask reader shared by all RAM imports."""
import atexit
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.util import find_spec
from itertools import count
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

from ..io.readers.zarr import check_source_access
from ..io.mesh_safety import MeshSafety, MeshComplexityExceeded, MeshCancelled
from ..io.mesher import LabelMesh
from .mesh_protocol import MeshLayout


@dataclass
class _MeshTransfer:
    request: int
    backend: str
    limit: int
    deadline: float
    current: Callable[[], bool] | None
    layout: MeshLayout | None = None
    segment: SharedMemory | None = None


def _read_job(plan, frame, limit, registration):
    level = plan.level
    check_source_access(level.source["source"])
    return dict(**level.source, dataset=registration, layout=level.layout, name=level.name,
                lo=plan.lo, hi=plan.hi, blocks=plan.blocks, frame=frame, limit=limit,
                batch_size=plan.batch_size)



class ReaderProcess:
    def __init__(self):
        self.process = None
        self.active = None
        self.retired = []
        self.mesh = None
        self.last_batch_at = 0.
        self._progress = 0
        self._ids = count(1)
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
        wheels = dict.fromkeys(str(Path(m.__file__).resolve().parents[1]) for m in (dask, zarr) if m.__file__)
        # Blender may keep its bundled site-packages off the host import path.
        # The child never needs to import bpy or register the extension.
        import bpy
        for module in ("zmesh", "openvdb"):
            try:
                spec = find_spec(module)
            except (ImportError, ValueError):
                continue  # Report a missing backend only when a mesh requests it.
            if spec and spec.origin:
                path = Path(spec.origin).parent
                wheels[str(path.parent if spec.submodule_search_locations else path)] = None
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        for root in ("LOCAL", "SYSTEM"):
            resource = bpy.utils.resource_path(root)
            if not resource:
                continue
            python = Path(resource) / "python"
            for site in (python / "lib" / version / "site-packages", python / "Lib" / "site-packages"):
                if site.is_dir():
                    wheels[str(site)] = None
        script = Path(__file__).with_name("reader_worker.py")
        self.process = subprocess.Popen(
            [str(self._python()), "-I", str(script), *wheels],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self.process.stdin and self.process.stdout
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
        registrations = dataset if isinstance(dataset, list) else [dataset] * len(reads)
        for registration, (plan, frame, limit) in zip(registrations, reads, strict=True):
            shape = tuple(b-a for a, b in zip(plan.lo, plan.hi))
            self.shapes.append(shape)
            jobs.append(_read_job(plan, frame, limit, registration))
        size = sum(prod(shape) for shape in self.shapes) * np.dtype("f4").itemsize
        self._submit(owner, size, dict(dataset=dataset, jobs=jobs, ready_at=ready_at))

    def start_mesh(self, owner, plan, *, frame, backend, detail=0, parameters=None, dataset=0, limit=0,
                   current=None, payload_limit=MeshSafety().payload):
        """Submit one label crop. Allocate the output only after a validated offer."""
        from .multiscale import BlockCache

        job = _read_job(plan, frame, limit, dataset)
        dtype = plan.level.array.dtype
        if dtype.kind not in "biuf":
            raise ValueError("Expected numeric label samples")
        local = job["source"].startswith("array://")
        values = None
        if local:
            values = plan.read(frame, BlockCache(), 0, labels=True).ravel(order="F")
        payload_limit = min(payload_limit, MeshSafety().payload)
        transfer = _MeshTransfer(next(self._ids), backend, payload_limit, time.monotonic() + 120, current)
        batch = dict(mesh=transfer.request, jobs=[job], backend=backend, detail=detail, parameters=parameters,
                     dtype=dtype.str, local=local, payload=payload_limit)
        self._submit(owner, values.nbytes if local else 0, batch, values)
        self.mesh = transfer

    def _mesh_reply(self, message):
        transfer = self.mesh
        if not isinstance(message, dict) or type(message.get("mesh")) is not int or message["mesh"] != transfer.request:
            raise ValueError("Mismatched mesh request")
        state = message.get("state")
        if state == "error":
            # A job error is terminal for this request only. Keep the worker and its cache.
            return RuntimeError(message["error"])
        if state == "cancelled":
            return MeshCancelled()
        if state == "complexity":
            return MeshComplexityExceeded("Label mesh exceeds the safety limit")
        if state == "offer" and transfer.layout is None:
            if message.get("backend") != transfer.backend:
                raise ValueError("Mismatched mesh backend")
            try:
                layout = MeshLayout(**message["counts"])
            except (KeyError, TypeError) as error:
                raise ValueError("Malformed mesh counts") from error
            layout.validate(transfer.limit)
            if isinstance(self.active, MeshJob):
                count = message.get("label_count")
                if type(count) is not int or not 0 <= count <= layout.vertices:
                    raise ValueError("Invalid label count")
                self.active.label_count = count
            transfer.layout = layout
            if self.active is None or (transfer.current and not transfer.current()):
                grant = dict(mesh=transfer.request, discard=True)
            else:
                if layout.size:
                    transfer.segment = SharedMemory(create=True, size=layout.size, track=False)
                grant = dict(mesh=transfer.request, size=layout.size,
                             segment=transfer.segment.name if transfer.segment else None)
            self.request = memoryview(json.dumps(grant).encode() + b"\n")
            self._send()
            return None
        if state != "done" or transfer.layout is None:
            raise ValueError("Unexpected mesh response")
        if self.active is None or (transfer.current and not transfer.current()):
            return MeshCancelled()
        buf = transfer.segment.buf if transfer.segment else b""
        mesh = LabelMesh(*(a.copy() for a in transfer.layout.arrays(buf)))
        if int(mesh.oid.max(initial=0)) != transfer.layout.max_id:
            raise ValueError("Inconsistent mesh IDs")
        return mesh

    def start_histogram(self, channel, values, lower, bins):
        # Reuse the input mapping for the small output after counting.
        size = max(values.nbytes, bins * 8)
        self._submit(channel, size, dict(histogram=bins, count=values.size, lower=lower), values)

    def _submit(self, owner, size, batch, values=None):
        if self.buffer is not None:
            raise RuntimeError("RAM reader already busy")
        if self.process is None or self.process.poll() is not None:
            self.restart()
        # Independently launched interpreters must not race to unlink the segment.
        # Separate flags so the worker cannot overwrite an early cancellation.
        self.buffer = SharedMemory(create=True, size=size + 2, track=False)
        assert self.buffer.buf is not None
        self._progress = 1  # The worker marks startup with 1 before decoding.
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
        if self.mesh is not None:
            if self.mesh.segment is not None:
                self.mesh.segment.unlink()
                self.mesh.segment.close()
            self.mesh = None
        if self.buffer is not None:
            atexit.unregister(self._release)
            self.buffer.unlink()
            self.buffer.close()
            self.buffer = None

    def _results(self):
        # Detach each array before closing the mapping. Channel normalization
        # mutates these arrays and the holder may retain them until the commit.
        assert self.buffer is not None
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
        assert self.process and self.process.stdin and self.request is not None
        try:
            count = self.process.stdin.write(self.request)
        except BlockingIOError:
            return
        if count:
            self.request = self.request[count:]

    def supersede(self):
        """Stop the obsolete batch without losing the worker's open arrays or LRU."""
        if self.active is not None:
            assert self.buffer is not None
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

    def timed_out(self, deadline):
        """Keep the shared reader alive while it completes batches, even on long downloads."""
        return time.monotonic() >= max(deadline, self.last_batch_at + 120)

    def poll(self):
        """Pipes carry only the request and a completion or error line."""
        try:
            if self.buffer is not None:
                progress = self.buffer.buf[self.cancel_offset + 1]
                if progress and progress != self._progress:
                    self._progress = progress
                    self.last_batch_at = time.monotonic()
            if self.mesh and self.timed_out(self.mesh.deadline):
                raise TimeoutError("Timed out meshing labels")
            deadline = time.monotonic() + 0.004
            while time.monotonic() < deadline:
                if self.request:
                    self._send()
                    return
                assert self.process and self.process.stdout
                chunk = self.process.stdout.read(8192)
                if chunk is None:
                    return
                self.header.extend(chunk)
                if not chunk or len(self.header) > 16384:
                    if self.discard_until is not None:
                        self.cancel()
                        return
                    if not chunk:
                        raise ConnectionError("RAM worker exited during a read")
                    raise RuntimeError("RAM worker sent an invalid response")
                if self.header.endswith(b"\n"):
                    if self.mesh is not None:
                        result = self._mesh_reply(json.loads(self.header))
                        self.header.clear()
                        if result is None:
                            return
                        self._release()
                        self.active = None
                        if self.discard_until is not None:
                            self.discard_until = None
                            return
                        if isinstance(result, Exception):
                            raise result
                        return result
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
            if self.buffer is not None:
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


@dataclass
class _Ticket:
    """Pending objects are the generation tokens for this client's planned views."""
    registration: int
    batch: list
    reads: list
    indices: tuple = ()
    retry_alone: bool = False
    result: list | Exception | None = None
    local: dict = field(default_factory=dict)

    def matches(self, batch):
        return len(self.batch) == len(batch) and all(
            previous is request for (_, previous), (_, request) in zip(self.batch, batch)
        )


def _same_view(left, right):
    a, af, _ = left
    b, bf, _ = right
    return (af == bf and a.level.name == b.level.name and a.level.stride == b.level.stride
            and a.level.layout == b.level.layout and a.level.array.dtype == b.level.array.dtype
            and "://" not in a.level.source["source"]
            and a.lo == b.lo and a.hi == b.hi and a.blocks == b.blocks
            and all(a.level.source.get(k) == b.level.source.get(k)
                    for k in ("source", "path", "axes", "channel", "stride")))


@dataclass(eq=False)
class MeshJob:
    """One extraction, shared only by equivalent consumers of the same holder."""
    client: object
    consumers: tuple
    label_count: int = 0

    @property
    def current(self):
        return any(channel in self.client.channels and channel.pending is pending
                   for channel, pending in self.consumers)

    def arguments(self):
        _, (key, _, _) = self.consumers[0]
        backend, parameters = key[-1]
        return dict(frame=key[0], backend=backend, parameters=dict(parameters))


class ReaderPool:
    """One bounded worker transfer, with separate waiters for each registration."""

    def __init__(self):
        self.reader = ReaderProcess()
        self.waiting = {}
        self.owner = None
        self.limits = {}
        self.tickets: dict[object, _Ticket] = {}
        self.inflight = {}
        self._registrations = set()
        self.mesh_job = None
        self.mesh_queue = {}
        self.mesh_retry = False
        self.mesh_blocking = False

    def queue_meshes(self, client):
        """Refresh queued work from live plans. A superseded job retains its slot until drained."""
        jobs = []
        for group in client._pending_groups("label_mesh"):
            if group[0].pending[2] is None:
                continue
            consumers = tuple((c, c.pending) for c in group)
            if self.mesh_job and any(c is old and pending is token
                                     for c, pending in consumers for old, token in self.mesh_job.consumers):
                continue
            jobs.append(MeshJob(client, consumers))
        if jobs:
            self.mesh_queue[client] = jobs
        else:
            self.mesh_queue.pop(client, None)

    def admit_mesh(self, *, blocking=False):
        """Never overlap native jobs or a draining transfer. Give grid reads priority."""
        if self.mesh_job or self.owner or self.waiting or not self.reader.drain():
            return None
        if not blocking and any(ticket.local or isinstance(ticket.result, list) for ticket in self.tickets.values()):
            return None
        while self.mesh_queue:
            client = next(iter(self.mesh_queue))
            jobs = self.mesh_queue.pop(client)
            job = jobs.pop(0)
            if jobs:
                self.mesh_queue[client] = jobs
            if job.current:
                self.mesh_job = job
                return job
        return None

    def finish_mesh(self, job, *, exceeded=False):
        if self.mesh_job is not job:
            return
        self.mesh_job = None
        if exceeded and job.current:
            for channel, pending in job.consumers:
                channel.reject_mesh(pending)

    def _dispatch_mesh(self, job):
        _, (_, budget, plan) = job.consumers[0]

        def current():
            # A competing grid waiter may be polling this transfer. Check the
            # Blender snapshot again at the grant and completion boundaries.
            return job.current and (self.mesh_blocking or job.client._current(None, None))

        self.reader.start_mesh(job, plan, **job.arguments(), dataset=job.client.registration,
                               limit=budget // 4, current=current)

    def _advance_mesh(self, *, blocking=False):
        """One pipe step. Grid waiters can also advance a preceding mesh."""
        job = self.mesh_job
        try:
            if job is None:
                job = self.admit_mesh(blocking=blocking)
                if job is None:
                    return
                self.mesh_retry = False
                self.mesh_blocking = blocking
                self._dispatch_mesh(job)
                return
            if not job.current:
                self.reader.supersede()
                if self.reader.drain():
                    self.finish_mesh(job)
                return
            try:
                result = self.reader.poll()
            except ConnectionError:
                if self.mesh_retry:
                    raise
                self.mesh_retry = True
                self._dispatch_mesh(job)
                return
            if result is None:
                return
        except MeshComplexityExceeded:
            self.finish_mesh(job, exceeded=True)
            return
        except Exception as error:
            if job is None:
                raise
            result = error
        self.finish_mesh(job)
        if job.current:
            job.client.receive_mesh(job, result)

    def pump_meshes(self, client, *, blocking):
        """Allow grids between extractions, including during synchronous loads."""
        deadline = time.monotonic() + 120
        while client in self.mesh_queue or (self.mesh_job and self.mesh_job.client is client):
            if self.owner is not None and not self.inflight:
                self.release_grid(self.owner)  # preempt histogram refinement
            if self.mesh_job is None and (self.waiting or self.inflight):
                if not blocking:
                    return False
                if self.inflight:
                    self._poll_inflight()
                else:
                    self._start(blocking=True)
            else:
                self._advance_mesh(blocking=blocking)
            if self.reader.timed_out(deadline):
                self.reader.cancel()
                self.mesh_job = None
                raise TimeoutError("Timed out waiting for label meshes")
            if not blocking:
                break
            time.sleep(.002)
        return client not in self.mesh_queue and not (self.mesh_job and self.mesh_job.client is client)

    def configure(self, limits):
        if limits != self.limits:
            self.limits = limits
            self.reader.configure(limits)

    def queue(self, client, batch, reads):
        """Collect the full scene before dispatch. Replace only this client's obsolete work."""
        current = self.tickets.get(client)
        if current and current.matches(batch):
            return
        if current:
            self.release_grid(client)
        if not batch:
            return
        if self.owner is not None and not self.inflight:
            self.release_grid(self.owner)  # Volume reads take priority over histogram refinement.
        ticket = self.tickets[client] = _Ticket(client.registration, batch, reads)
        if not reads:
            return
        # A late identical waiter may join the current transfer. Never attach a
        # newly opened registration to bytes from before its reload.
        if client.registration in self._registrations:
            for active in list(self.inflight.values()):
                if (active.registration in self._registrations and len(reads) == len(active.reads)
                        and all(_same_view(a, b) for a, b in zip(reads, active.reads))):
                    ticket.indices = active.indices
                    self.inflight[client] = ticket
                    return
        self.waiting[client] = None

    def _start(self, *, blocking):
        if self.mesh_job or self.owner is not None or not self.waiting or not self.reader.drain():
            return
        reads: list = []
        registrations: list[int] = []
        ready_at = 0.
        for client in list(self.waiting):
            ticket = self.tickets[client]
            if ticket.retry_alone and reads:
                break
            start = len(reads)
            reads.extend(ticket.reads)
            registrations.extend([ticket.registration] * len(ticket.reads))
            ticket.indices = tuple(range(start, len(reads)))
            self.inflight[client] = ticket
            del self.waiting[client]
            if not blocking:
                ready_at = max(ready_at, *(c.ready_at for c, _ in ticket.batch))
            if ticket.retry_alone:
                break
        self.owner = next(iter(self.inflight))
        if not ticket.retry_alone:
            self._registrations = set(self.limits)
        try:
            self.reader.start(self, reads, ready_at=ready_at, dataset=registrations)
        except Exception as error:
            self._finish(error)

    def _finish(self, results):
        used = set()
        # A broken source should not prevent unrelated holders from updating.
        isolate = isinstance(results, RuntimeError) and len(self.inflight) > 1
        for client, ticket in self.inflight.items():
            if isolate:
                ticket.retry_alone = True
                self.waiting[client] = None
            elif isinstance(results, Exception):
                ticket.result = results
            else:
                # Downstream normalization writes in place. A late fan-out
                # therefore needs a private copy before any client sees it.
                ticket.result = [results[i].copy(order="F") if i in used else results[i]
                                 for i in ticket.indices]
                used.update(ticket.indices)
        self.inflight.clear()
        self._registrations.clear()
        self.owner = None

    def _poll_inflight(self):
        try:
            results = self.reader.poll()
        except Exception as error:
            self._finish(error)
        else:
            if results is not None:
                self._finish(results)

    def poll(self, client, *, blocking=False):
        ticket = self.tickets[client]
        if ticket.result is None:
            if self.mesh_job:
                self._advance_mesh(blocking=blocking)
            if self.inflight and (blocking or client in self.inflight):
                self._poll_inflight()
            if ticket.result is None:
                self._start(blocking=blocking)
        if isinstance(ticket.result, Exception):
            raise ticket.result
        return ticket.result

    def read_sync(self, client, reads):
        """Renders and imports wait for their own results, including any queued peers."""
        if self.owner is not None and not self.inflight:
            self.release_grid(self.owner)  # low priority histogram
        # Standalone callers can submit plans without a Blender stream.
        standalone = not any(c is client for c in self.tickets)
        if standalone:
            registration, client = client.registration, object()
            self.tickets[client] = _Ticket(registration, [], reads)
            self.waiting[client] = None
        try:
            deadline = time.monotonic() + 120
            while (result := self.poll(client, blocking=True)) is None:
                if self.reader.timed_out(deadline):
                    self.reader.cancel()
                    error = TimeoutError("Timed out reading volume data")
                    self._finish(error)
                    raise error
                time.sleep(.002)
            return result
        finally:
            if standalone:
                self.release(client)

    def local_result(self, client, channel, plan):
        """Only identical local array objects can share a computation in this batch."""
        from .multiscale import BlockCache, read_plans

        current = self.tickets[client]
        if channel not in current.local:
            reads, destinations = [], []
            cache = BlockCache()
            for ticket in self.tickets.values():
                for stream, (key, _, other) in ticket.batch:
                    if (other is None or stream in ticket.local or not stream.channel.data.is_anonymous
                            or other.level.array is not plan.level.array):
                        continue
                    shape = tuple(b - a for a, b in zip(other.lo, other.hi))
                    output = np.zeros(shape, dtype="f4", order="F")
                    reads.append((other, key[0], cache, 0, output))
                    destinations.append((ticket, stream, output))
            read_plans(reads)
            for ticket, stream, output in destinations:
                ticket.local[stream] = output
        return current.local[channel]

    def acquire(self, client):
        """Histograms run only while no volume transfers are waiting."""
        if self.owner is client:
            return True
        if self.mesh_job or self.mesh_queue or self.waiting or self.owner is not None or not self.reader.drain():
            return False
        self.owner = client
        return True

    def release(self, client):
        self.mesh_queue.pop(client, None)
        if self.mesh_job and self.mesh_job.client is client:
            self.reader.supersede()
            # Keep the native worker busy until its cancellation is acknowledged.
            for channel, pending in self.mesh_job.consumers:
                if channel.pending is pending:
                    channel.pending = channel.last_view = None
        self.release_grid(client)

    def release_grid(self, client):
        self.waiting.pop(client, None)
        self.tickets.pop(client, None)
        self.inflight.pop(client, None)
        if self.owner is client:
            self.owner = next(iter(self.inflight), None)
            if self.owner is None:
                self.reader.supersede()
                self._registrations.clear()

    def tick(self):
        self.reader.reap()
        if self.mesh_job and not self.mesh_job.current:
            self._advance_mesh()
        if self.owner is None and self.reader.drain():
            self.reader.flush_controls()

    def clear(self):
        self.mesh_queue.clear()
        self.mesh_job = None
        self.waiting.clear()
        self.tickets.clear()
        self.inflight.clear()
        self._registrations.clear()
        self.owner = None

    def close(self):
        self.clear()
        self.limits = {}
        self.reader.close()
