"""Report per-source progress to the active scene or the background job file."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import bpy


_progress_path = None
_source_progress = ContextVar("source_progress", default=None)


def source_lines(messages):
    """Show file names only for multi-source jobs, disambiguating equal names."""
    if len(messages) == 1:
        return next(iter(messages.values()))
    names = [Path(source).name for source in messages]
    counts = Counter(names)
    return "\n".join(
        f"{name if counts[name] == 1 else source} · {message}"
        for (source, message), name in zip(messages.items(), names) if message
    )


@contextmanager
def source_progress(messages, source):
    """Keep only the latest line per file for the duration of this export."""
    token = _source_progress.set((messages, source))
    try:
        yield
    finally:
        _source_progress.reset(token)


def set_progress_path(path):
    global _progress_path
    _progress_path = Path(path) if path is not None else None


def log(string):
    progress = _source_progress.get()
    if progress is not None:
        messages, source = progress
        messages[source] = string
        string = source_lines(messages)
    if _progress_path is not None:
        temporary_path = _progress_path.with_suffix(".tmp")
        temporary_path.write_text(str(string), encoding="utf-8")
        temporary_path.replace(_progress_path)
        return None
    bpy.context.scene.MiN_progress_str = string
    return None


def clear_progress():
    bpy.context.scene.MiN_progress_str = ""
    return None
