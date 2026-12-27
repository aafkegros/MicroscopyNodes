from pathlib import Path
from typing import Any, Dict, List, Literal

import numpy as np
from pydantic import BaseModel, Field, TypeAdapter, field_serializer


def file_revision(source: str) -> str:
    """Identify local single-file replacements without walking stores or opening URLs."""
    if "://" in source:
        return ""
    import stat
    try:
        info = Path(source).stat()
    except OSError:
        return ""
    if not stat.S_ISREG(info.st_mode):
        return ""
    return f"{info.st_dev:x}-{info.st_ino:x}-{info.st_size:x}-{info.st_mtime_ns:x}-{info.st_ctime_ns:x}"


def _json_safe(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


class ChannelImportModel(BaseModel):
    """Node inputs and display metadata for a grid or a label mesh."""
    constructors: List[Dict[str, Any]] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @property
    def file_backed(self):
        return bool(self.constructors) and "template_str" in self.constructors[0]

    @field_serializer("metadata", when_used="json")
    def serialize_metadata(self, metadata):
        return _json_safe(metadata)


Products = dict[Literal["grid", "label_mesh"], ChannelImportModel]
file_results = TypeAdapter(dict[str, Products])


def write_mask(cache_path, mask):
    mask = np.asarray(mask, dtype=bool)
    if mask.ndim != 3:
        raise ValueError("mask must be a three-dimensional boolean array")
    mask_path = Path(cache_path) / "visibility_mask.npy"
    mask_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = mask_path.with_suffix(".tmp.npy")
    np.save(temporary_path, mask, allow_pickle=False)
    temporary_path.replace(mask_path)
    return str(mask_path), mask
