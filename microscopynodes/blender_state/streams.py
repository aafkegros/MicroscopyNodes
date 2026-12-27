"""Blender timers, shared reader and budgets for active RAM imports."""
from itertools import count
import time
import traceback
from typing import TYPE_CHECKING

import bpy

from ..file_to_array.gui_adapter import load_error_message
from ..handle_blender_structs.progress_handling import source_lines
from ..io.reader_process import ReaderPool
from ..ui.preferences import addon_preferences


if TYPE_CHECKING:
    from .in_memory import StreamingDataset

_streams: list["StreamingDataset"] = []
registrations = count(1)
pool = ReaderPool()


def stream_for_holder(holder):
    return next((s for s in _streams if s.holder == holder), None)


def register(stream):
    # Rebalance with the replacement counted once. Keep the old reader alive
    # until registration succeeds so a failed refresh can resume the old view.
    previous = stream_for_holder(stream.holder)
    if previous is not None:
        _streams.remove(previous)
    _streams.append(stream)
    try:
        _refresh_scene(stream.scene, budget_only=True)
        _ensure_timer()
    except Exception:
        if stream in _streams:
            _streams.remove(stream)
        if previous is not None:
            _streams.append(previous)
        _rebalance()
        raise
    if previous is not None:
        pool.release(previous)
    if _frame_changed not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(_frame_changed)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if _history_changed not in handlers:
            handlers.append(_history_changed)
    if stop_streams not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(stop_streams)


def _ensure_timer():
    if not bpy.app.background and not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=0.05)


def _saved_holders(scene):
    """Discover suspended holders without opening any source or changing Blender."""
    from ..blender_objects.holder import Holder
    from ..handle_blender_structs.dependent_props import valid_reload_object

    for holder in scene.objects:
        if holder.get(Holder.PACKED) and valid_reload_object(holder, scene):
            current = stream_for_holder(holder)
            if current is None or current.unavailable:
                yield holder, current


def can_restart_reader(context):
    return not context.window_manager.MiN_load_running and (
        bool(_streams) or any(_saved_holders(context.scene)))


def _resume(context, dataset, previous):
    """Read applied import sockets only. Leave pending edits and the graph untouched."""
    from ..data_model import ImportBatch
    from .import_pipeline import _reopen_grids
    from .in_memory import StreamingDataset
    from .sources import is_stream_input, source_id

    holder = dataset.holder.object
    opened = {c.channel.identifier for c in previous.channels} if previous else set()
    nodes = [node for node in dataset._imports() if not node.get("_MiN_unloaded")
             and is_stream_input(node, holder) and node.inputs["Source"].default_value == "In RAM"
             and source_id(node) not in opened]
    channels, missing = _reopen_grids(nodes)
    for node in nodes:
        if hasattr(node, "import_error"):
            key = source_id(node)
            if key in missing:
                node.import_error = "Source offline · " + missing[key][1]
            elif node.import_error.startswith("Source offline · "):
                node.import_error = ""
    if channels:
        stream = StreamingDataset(context, ImportBatch(channels=channels), previous=previous)
        stream.holder = holder
        stream.dataset_origin = -dataset.holder.dataset_intermediate_bbox[0]
        stream.unavailable = missing
        stream.attach(dataset, resume=True)
    elif previous:
        previous.unavailable = missing
    return missing.values()


def reader_stopped():
    return bool(_streams) and (pool.reader.stopped or (
        not bpy.app.background and not bpy.app.timers.is_registered(_poll)))


def restart_reader(context=None):
    """Restart active reads and resume saved RAM imports in the current scene."""
    context = context or bpy.context
    if _streams:
        _ensure_timer()
        pool.clear()
        pool.reader.restart()
    for stream in _streams:
        stream.retrying_read = False
        for channel in stream.channels:
            channel.last_view = channel.error = None
    failures = []
    from .dataset import Dataset
    for holder, previous in list(_saved_holders(context.scene)):
        try:
            dataset = Dataset._from_scene(context.scene, holder)
            failures.extend(_resume(context, dataset, previous))
        except Exception as exc:
            failures.append((holder.name, str(exc)))
    return _errors_by_source(failures)


def _errors_by_source(failures):
    lines: dict[str, set[str]] = {}
    for path, error in failures:
        lines.setdefault(path, set()).add(error)
    return source_lines({path: "\n".join(sorted(errors)) for path, errors in lines.items()})


def _history_changed(*_):
    # Defer Blender data access until the next refresh.
    for stream in _streams:
        stream.needs_rebind = True


def _views(stream):
    """Use one representative per compatible demand, across all trees of a holder."""
    views: dict[tuple, int] = {}
    for i, channel in enumerate(stream.channels):
        if channel.visible:
            views.setdefault(channel.demand, i)
    return views.values()


def _demand(stream):
    return len(_views(stream))


def _budgets(streams):
    """Split the limit fairly across active holders, then unique visible views."""
    counts = {s: _demand(s) for s in streams}
    share = (addon_preferences().ram_limit_mib << 20) // max(1, sum(bool(n) for n in counts.values()))
    return {s: share // n if n else 0 for s, n in counts.items()}


def _limits(budgets):
    # Each visible view contributes its share to the worker's bounded cache.
    return {s.registration: {i: budget // 4 for i in _views(s)}
            for s, budget in budgets.items()}


def _reserve(budgets):
    """Charge each old mesh once, including a holder awaiting replacement."""
    active = sum(bool(b) for b in budgets.values())
    if not active:
        return
    # Inactive holders can still contain the previous frame until the clear commits.
    idle = sum(s.resident_bytes() for s, b in budgets.items() if not b)
    idle += pool.unbudgeted_bytes(budgets)
    for stream in budgets:
        count = _demand(stream)
        if count:
            held = stream.resident_bytes() + (idle + active - 1) // active
            stream.resident_per_view = (held + count - 1) // count
        else:
            stream.resident_per_view = 0


def budget_for(stream):
    # A staged replacement borrows its holder's share. Evict old caches before
    # allocating the incoming transfer, without registering an uncommitted job.
    others = [s for s in _streams if s.holder != stream.holder]
    budgets = _budgets([*others, stream])
    _reserve(budgets)
    if stream.holder_uid is None and stream.last_budget != budgets[stream]:
        pool.reader.configure(_limits(budgets))
    return budgets[stream]


def _rebalance():
    budgets = _budgets(_streams)
    _reserve(budgets)
    pool.configure(_limits(budgets))
    return budgets


def _poll():
    if not bpy.app.is_job_running("RENDER"):
        try:
            _refresh_scene(bpy.context.scene)
        except Exception:
            # Blender unregisters timers that let an exception escape.
            traceback.print_exc()
            return 1. if _streams else None
    if _streams:
        now = time.monotonic()
        if pool.reader.buffer is not None or pool.waiting or any(s.fast_until > now for s in _streams):
            return .01
        return .04
    return None


def _frame_changed(scene, depsgraph=None):
    # Blender evaluates a render graph even for a still at the current frame.
    # Its animated camera and holder can differ from the viewport graph.
    if depsgraph is not None and depsgraph.mode == "RENDER":
        _refresh_scene(scene, render_graph=depsgraph)
    elif bpy.app.background and not bpy.app.is_job_running("RENDER"):
        _refresh_scene(scene)
    # In the UI the timer reads the evaluated holder and commits samples
    # after Blender finishes changing frames, including for instant cache hits.


def _loaded_scale(channels):
    """Report the applied levels, even while the next view is pending."""
    sources: dict[str, list] = {}
    for c in channels:
        if c.enabled:
            sources.setdefault(c.channel.data.source, []).append(c)
    return source_lines({source: _source_scale(group) for source, group in sources.items()})


def _source_scale(channels):
    if all(c.scale_label is None for c in channels):
        return ""
    levels = [c.scale_label or "…" for c in channels]
    if len(set(levels)) == 1:
        return levels[0]
    return ", ".join(f"{c.channel.name}: {level}" for c, level in zip(channels, levels))


def _refresh_failed(stream, error):
    pool.release(stream)
    if isinstance(error, ReferenceError):
        _streams.remove(stream)
        return
    # Planning, histogram and mesh failures can happen without a pending read.
    pending = [c for c in stream.channels if c.pending is not None]
    for channel in pending or stream.channels:
        channel.pending = None
        channel.error = load_error_message(channel.channel.data.source, str(error) or type(error).__name__)


def _refresh_scene(scene, *, budget_only=False, render_graph=None):
    for stream in list(_streams):
        try:
            if stream.needs_rebind:
                pool.release(stream)
                if stream.rebind():
                    continue
            elif (stream.scene.objects.get(stream.holder.name) == stream.holder and
                    (not stream.window or stream.window in bpy.context.window_manager.windows[:])):
                continue
        except (ReferenceError, AttributeError, KeyError):
            pass
        _streams.remove(stream)
        pool.release(stream)

    interactive = not bpy.app.background and render_graph is None
    from .in_memory import scene_view
    ready = []
    active = [s for s in _streams if s.scene == scene]
    for stream in _streams:
        if stream.scene != scene:
            pool.release(stream)
    if active:
        try:
            projection = scene_view(scene, bpy.context.window or active[0].window, render_graph)
        except Exception as error:
            for stream in active:
                _refresh_failed(stream, error)
            active.clear()
    for stream in active:
        try:
            stream.prepare_view(render_graph, projection=projection)
            if not stream.channels:
                from ..blender_objects.holder import Holder

                if not stream.unavailable or not any(stream.offline_nodes()):
                    Holder(stream.holder).enable_packed_volume_data(False)
                stream.holder.pop("_MiN_stream_id", None)
                _streams.remove(stream)
                pool.release(stream)
                continue
            ready.append(stream)
        except Exception as error:
            _refresh_failed(stream, error)

    budgets = _rebalance()
    planned = []
    for stream in ready:
        # Registering a replacement can exchange visible sources without
        # changing the total budget. Replan whenever the live selection differs.
        if (budget_only and not stream.repack and stream.last_budget == budgets[stream]
                and all(bool(c.last_view) == c.visible for c in stream.channels)):
            continue
        try:
            if stream.refresh(interactive=interactive, budget=budgets[stream], defer=True):
                planned.append(stream)
        except Exception as error:
            _refresh_failed(stream, error)

    # No reader submission or mesh update until every holder has been planned.
    for stream in planned:
        pool.queue(stream, *stream._batch())
    for stream in planned:
        try:
            stream.pump(interactive=interactive, render_graph=render_graph, projection=projection)
        except Exception as error:
            _refresh_failed(stream, error)

    channels = [c for s in _streams if s.scene == scene for c in s.channels]
    failures = [(c.channel.data.source, c.error) for c in channels if c.error]
    for stream in ready:
        if stream.unavailable:
            from .sources import source_id
            live = {source_id(n) for n in stream.offline_nodes()}
            stream.unavailable = {k: v for k, v in stream.unavailable.items() if k in live}
            failures.extend(stream.unavailable.values())
    error_log = _errors_by_source(failures)
    loading = any(c.pending is not None for c in channels)
    selected = next((s for s in _streams if s.scene == scene and s.holder == scene.MiN_reload), None)
    if any(s.retrying_read for s in _streams if s.scene == scene):
        message = "Reader exited · retrying…"
    elif pool.reader.stopped and channels:
        message = "Reader stopped · restart next to slice culling"
    elif loading:
        message = selected.loading_status() if selected else "Loading…"
    else:
        message = _loaded_scale(selected.channels) if selected else ""
    if scene.MiN_ram_status != message:
        scene.MiN_ram_status = message

    # Only update our own errors. Other logs belong to the import operator.
    current = scene.MiN_progress_str
    if not current or current.startswith("RAM error:"):
        log = f"RAM error: {error_log}" if error_log else ""
        if current != log:
            scene.MiN_progress_str = log
    if not _streams:
        stop_streams()


def detach_stream(holder):
    """Stop only this holder's reader, including any unfinished batch."""
    for stream in list(_streams):
        if stream.holder == holder:
            _streams.remove(stream)
            pool.release(stream)
    if not _streams:
        bpy.context.scene.MiN_ram_status = ""
        stop_streams()
    else:
        _refresh_scene(bpy.context.scene, budget_only=True)


def stop_streams(*_):
    _streams.clear()
    pool.close()
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    for handlers, callback in ((bpy.app.handlers.frame_change_post, _frame_changed),
                               (bpy.app.handlers.undo_post, _history_changed),
                               (bpy.app.handlers.redo_post, _history_changed),
                               (bpy.app.handlers.load_pre, stop_streams)):
        if callback in handlers:
            handlers.remove(callback)
