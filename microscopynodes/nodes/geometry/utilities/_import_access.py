"""Operations on a single Blender import instance shared by both nodebpy groups."""
from collections.abc import Sequence
from typing import Literal, NamedTuple, Self, TYPE_CHECKING, overload

import bpy
import numpy as np

from ....models.types import Affine, CacheOption, FilePath, Image, PixelSize, Resolution
if TYPE_CHECKING:
    from microscopynodes import SourceModel
else:
    from ....models import SourceModel


class ImportSettings(NamedTuple):
    """One read of an import's controls or applied sockets. No data is opened."""

    path: str
    channel: int
    resolution: Resolution
    cache_option: CacheOption | None
    cache_path: str | None
    mesher: Literal["zmesh", "openvdb"] | None = None
    mesh_resolution: int | None = None
    adaptivity: float | None = None
    reduction_factor: int | None = None
    max_error: float | None = None

    @property
    def mesh_parameters(self):
        return {key: value for key in ("adaptivity", "reduction_factor", "max_error")
                if (value := getattr(self, key)) is not None}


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
    from ....io.cache.generate import channel_cache_path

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


def applied_mesher(node):
    """Read the effective backend and parameters, including older preset-only groups."""
    from ....io.mesher import LabelMesher
    backend = node.inputs.get("Mesher")
    return LabelMesher(backend.default_value if backend else "zmesh",
                       node.inputs["resolution"].default_value, **node.get("_MiN_mesh_parameters", {}))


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
    settings = ImportSettings(inputs["original_path"].default_value, inputs["channel_ix"].default_value,
                              resolution, option, root or None)
    if "Geometry" in node.outputs:
        mesh = applied_mesher(node)
        settings = settings._replace(mesher=None if node.get("_MiN_auto_mesher") else mesh.backend,
                                     mesh_resolution=mesh.mesh_resolution, **mesh.parameters)
    return settings


class _ImportAccess:
    node: bpy.types.GeometryNodeGroup | bpy.types.GeometryNodeCustomGroup

    @property
    def is_ram(self) -> bool:
        """Whether this binding uses RAM data, including saved offline samples."""
        return is_ram(self.node)

    @property
    def applied_settings(self) -> ImportSettings:
        """Read path, channel, resolution, cache_option and cache_path from the live binding."""
        return applied_settings(self.node)

    @property
    def requested_settings(self) -> ImportSettings:
        """Read the editor controls. Ordinary groups only have applied settings."""
        settings = getattr(self.node, "requested_settings", None)
        return settings if settings is not None else self.applied_settings

    @property
    def cache_option(self) -> CacheOption | None:
        """Applied storage, or None if a legacy group has no identifiable cache location."""
        return self.applied_settings.cache_option

    @property
    def cache_path(self) -> str | None:
        """Custom cache root for PATH storage, otherwise None."""
        return self.applied_settings.cache_path

    @property
    def resolution(self) -> Resolution:
        """Applied zero-based level or `"dynamic"` for adaptive RAM sampling."""
        return self.applied_settings.resolution

    def apply_settings(self) -> Self:
        """Apply pending node edits synchronously, including any required file export.

        Returns this wrapper. Unchanged settings leave the current binding in place.
        """
        from ....importing.pipeline import run_import
        from ....importing.node_updates import settings_request

        if self.requested_settings != self.applied_settings:
            run_import(settings_request(self.node))
        return self

    def update_storage(
        self, *, cache_option: CacheOption | None = None, cache_path: FilePath | None = None,
        resolution: Resolution | Literal["current"] | None = "current",
    ) -> Self:
        """Rebind one managed import in place, keeping downstream links and calibration.

        Omit a setting to keep it. For RAM, `None` and `"dynamic"` select adaptive
        sampling. Moving a dynamic import to files uses its reference level unless
        a specific level is supplied. PATH needs an existing cache directory.
        """
        from ....importing.node_updates import update_storage
        update_storage(self.node, cache_option, cache_path, resolution)
        return self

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

    @overload
    def update_source(
        self, source: SourceModel, *, name: str | None = None,
        resolution: Resolution | Literal["current"] | None = "current",
    ) -> Self: ...

    @overload
    def update_source(
        self, source: FilePath, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: Resolution | Literal["current"] | None = "current",
    ) -> Self: ...

    @overload
    def update_source(
        self, source: Image, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: Resolution | Literal["current"] | None = "current",
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
        unit: str | float = "µm",
    ) -> Self: ...

    def update_source(
        self, source: SourceModel | FilePath | Image, *, channel: int | None = None,
        name: str | None = None, axes_order: str | None = None,
        resolution: Resolution | Literal["current"] | None = "current",
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
        unit: str | float | None = None,
    ) -> Self:
        """Replace this import in place and return the same wrapper. Downstream links and shaders stay intact.

        A file or array keeps the node label unless `name` is supplied. A `SourceModel` supplies its
        own name and calibration. Files use reader calibration. For arrays, use XYZ `pixel_size`
        or `affine`, or supply `scale` and `translate` in array order. Units must match the holder.

        Keep applied storage and sampling mode by default. A fixed file level must exist in the
        new file. Arrays use level 0 and models use their configured level. In RAM, `None` and
        `"dynamic"` request adaptive sampling. File caches require fixed levels.
        """
        from ....importing.node_updates import update_source
        update_source(self.node, source, channel=channel, name=name, axes_order=axes_order,
                      resolution=resolution, pixel_size=pixel_size, affine=affine,
                      scale=scale, translate=translate, unit=unit)
        return self

    def update_affine(self, affine: Affine) -> None:
        """Set the absolute 4×4 XYZ voxel transform in dataset units, keeping holder bounds fixed."""
        from ....importing.node_updates import update_affine
        update_affine(self.node, affine)
