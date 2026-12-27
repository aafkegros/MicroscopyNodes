"""Operations on a single Blender import instance shared by both nodebpy groups."""
from typing import NamedTuple, Self, TYPE_CHECKING

import bpy
import numpy as np

from ....data_model import Affine, CacheOption, Resolution
if TYPE_CHECKING:
    from .... import SourceModel
else:
    from ....data_model import SourceModel


class ImportSettings(NamedTuple):
    """One read of a volume import's controls or applied sockets. No data is opened."""

    path: str
    channel: int
    resolution: Resolution
    cache_option: CacheOption | None
    cache_path: str | None


def is_bound(node) -> bool:
    """Queued and unloaded nodes have no live data, even if a path has been set."""
    if node.get("_MiN_unloaded"):
        return False
    if "_MiN_source_id" in node:
        return True
    path = node.inputs.get("original_path")
    return bool(path and path.default_value)


def _packed(node) -> bool:
    return "Source" in node.inputs and node.inputs["Source"].default_value == "In RAM"


def is_ram(node) -> bool:
    return is_bound(node) and _packed(node)


def scale_mode(node) -> str:
    mode = node.inputs.get("Scale Mode")
    return mode.default_value if mode is not None else "Static Scale"


def reference_level(node) -> int:
    """Fixed source level used for calibration even during dynamic streaming."""
    return node.inputs["scale"].default_value


def _legacy_storage(node):
    # Legacy groups store a resolved directory. A holder default is only
    # evidence when it resolves to the same location as the actual socket.
    from pathlib import Path
    from ....io.generate import channel_cache_path

    root = node.inputs["cache_dir"].default_value
    if not root:
        return None, ""
    holder = node.inputs["Holder"].default_value
    policy = holder.get("_MiN_cache_option") if holder else None
    path = holder.get("_MiN_cache_path", "") if holder else ""
    actual = Path(bpy.path.abspath("//" if root == "/" else root))
    for option in dict.fromkeys((policy, "WITH_PROJECT", "TEMPORARY")):
        if option not in {"WITH_PROJECT", "TEMPORARY", "PATH"}:
            continue
        if (option == "WITH_PROJECT" and not bpy.data.filepath) or (option == "PATH" and not path):
            continue
        if Path(channel_cache_path(option, path, "")).parent == actual:
            return option, path if option == "PATH" else ""
    return ("PATH", str(actual)) if actual.is_absolute() and root != "/" else (None, "")


def applied_settings(node) -> ImportSettings:
    """Read the binding without inspecting pending edits or constructing a wrapper."""
    inputs = node.inputs
    resolution: Resolution = "dynamic" if scale_mode(node) == "Multiscale" else reference_level(node)
    option: CacheOption | None
    root: str | None
    if _packed(node):
        option, root = "IN_RAM", None
    elif "_MiN_location" in node:
        option = node["_MiN_location"]
        if option == "IN_RAM":
            option = "PATH"
        root = node.get("_MiN_cache_root", inputs["cache_dir"].default_value) if option == "PATH" else None
    else:
        option, root = _legacy_storage(node)
    return ImportSettings(inputs["original_path"].default_value, inputs["channel_ix"].default_value,
                          resolution, option, root or None)


class _ImportAccess:
    node: bpy.types.GeometryNodeGroup | bpy.types.GeometryNodeCustomGroup

    @property
    def is_bound(self) -> bool:
        """Whether the import has been bound to data, regardless of visibility or reader status."""
        return is_bound(self.node)

    @property
    def affine(self) -> np.ndarray:
        """Read a copy of the absolute XYZ transform in physical dataset units."""
        from ..affine import absolute
        return absolute(self.node)

    @property
    def path(self) -> str:
        """Original file path or in-session array URI stored on this instance."""
        return self.node.inputs["original_path"].default_value

    @property
    def channel_index(self) -> int:
        """Zero-based channel index within the original data."""
        return self.node.inputs["channel_ix"].default_value

    def update_source(self, source: SourceModel) -> Self:
        """Rebind this instance and return it. Other imports keep their current data."""
        from ....blender_state.node_updates import update_source
        update_source(self.node, source)
        return self

    def update_affine(self, affine: Affine) -> None:
        """Set this import's absolute XYZ transform in dataset units."""
        from ....blender_state.node_updates import update_affine
        update_affine(self.node, affine)
