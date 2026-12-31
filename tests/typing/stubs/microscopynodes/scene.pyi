"""Live Blender handles. Graph operations require an active editing context."""
from collections.abc import Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any, Literal, Self, overload
from numpy import ndarray
from cmap import Colormap, ColormapLike
from bpy.types import NodesModifier, Scene as BlenderScene
from bpy.types import GeometryNodeTree, Material, Node, NodeSocket, NodeTreeInterfacePanel, NodeTreeInterfaceSocket, Object
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket, Socket
from microscopynodes.nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes
from .models import Contrast, Affine, Image, PixelSize, Resolution, Cache, ChannelModel, ChannelVizModel, SourceModel, DatasetModel, Path, SceneModel
from .shader import MeshBranch, MeshShader, VolumeBranch, VolumeShader

class Scene:
    """Live scene-wide placement controls shared by all holders."""
    scene: BlenderScene
    def __init__(self, scene: BlenderScene | None = None) -> None: ...
    @property
    def scene_model(self) -> SceneModel: ...
    import_scale: Literal[
        "AUTO_SCALE", "NANOMETER_SCALE", "NANOMETER_DECIMETER_SCALE",
        "NANOMETER_CENTIMETER_SCALE", "MICROMETER_SCALE",
        "MICROMETER_DECIMETER_SCALE", "MICROMETER_CENTIMETER_SCALE",
        "MILLIMETER_SCALE", "MILLIMETER_DECIMETER_SCALE",
        "MILLIMETER_CENTIMETER_SCALE", "METER_SCALE",
        "METER_DECIMETER_SCALE", "METER_CENTIMETER_SCALE",
    ]
    @classmethod
    def current(cls) -> Scene: ...
    @property
    def output_scale(self) -> float:
        """Physical meters represented by one Blender meter."""
        ...

class ObjectHandle:
    object: Object
    @property
    def gn_mod(self) -> NodesModifier: ...
    @property
    def node_group(self) -> GeometryNodeTree: ...

class Holder(ObjectHandle):
    @property
    def dataset_size(self) -> ndarray: ...
    @property
    def dataset_extents(self) -> ndarray: ...

class ChannelInput:
    """Live Geometry Nodes modifier input, resolved by socket identifier."""
    identifier: str
    @property
    def socket(self) -> NodeTreeInterfaceSocket: ...
    @property
    def modifier_input(self) -> Any: ...
    value: Any
    def keyframe_insert(self, *, frame: float) -> bool: ...

class _Channel:
    @property
    def inputs(self) -> Mapping[str, ChannelInput]: ...
    @property
    def input_panel(self) -> NodeTreeInterfacePanel | None: ...
    def remove_input(self, name: str) -> None: ...
    def expose_input(self, name: str, socket: Socket | NodeSocket, *,
                     min_value: float | None = None, max_value: float | None = None) -> ChannelInput: ...
    @property
    def shader_slot(self) -> int | None: ...
    @property
    def identifier(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def included(self) -> bool | None:
        """Current import control, or None for a derived output or computed link."""
        ...
    visible: bool

class VolumeChannel(_Channel):
    @property
    def import_node(self) -> ImportMicroscopyVolume | None: ...
    @property
    def shader(self) -> VolumeBranch: ...
    @property
    def grid(self) -> FloatSocketGrid:
        """Upstream socket feeding this bundle entry, including processing."""
        ...

class MeshChannel(_Channel):
    @property
    def import_node(self) -> ImportMicroscopyVolume | ImportMicroscopyMeshes | None: ...
    @property
    def shader(self) -> MeshBranch: ...
    @property
    def mesh(self) -> GeometrySocket: ...

class MultiChannelObject(ObjectHandle):
    """Lazy handle. Entering the first edit creates its Blender resources."""
    @property
    def exists(self) -> bool:
        """Whether the representation already has a Blender object."""
        ...
    def __init__(self, obj: Object) -> None: ...
    @property
    def sources(self) -> Mapping[str, ImportMicroscopyVolume | ImportMicroscopyMeshes]: ...
    @property
    def material(self) -> Material: ...
    @property
    def node_tree(self) -> GeometryNodeTree: ...
    @property
    def bundle_socket(self) -> BundleSocket: ...

    def __call__(self) -> AbstractContextManager[Self]: ...
    def edit(self) -> AbstractContextManager[Self]: ...
    @property
    def dataset(self) -> Dataset: ...
    def sort_channel_inputs(self) -> None: ...
    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        """Read a processed volume channel, using a named grid across trees."""
        ...

    @property
    def local_name(self) -> str: ...
    @property
    def channels(self) -> Mapping[str, VolumeChannel | MeshChannel]: ...
    @overload
    def import_grid(
        self, source: SourceModel, *, name: str | None = None, resolution: Resolution | None = None,
        normalized: bool = True,
        cache_option: Cache | None = None, cache_path: Path | None = None,
    ) -> ImportMicroscopyVolume: ...

    @overload
    def import_grid(
        self, source: Path, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: Resolution | None = None,
        normalized: bool = True,
        cache_option: Cache | None = None, cache_path: Path | None = None,
    ) -> ImportMicroscopyVolume: ...

    @overload
    def import_grid(
        self, source: Image, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: Resolution | None = None,
        normalized: bool = True,
        cache_option: Cache | None = None, cache_path: Path | None = None,
        pixel_size: PixelSize | None = None,
        affine: Affine | None = None, scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
    ) -> ImportMicroscopyVolume: ...

    def import_labelmask(
        self, source: SourceModel | Path | Image, *, channel: int | None = None,
        name: str | None = None, axes_order: str | None = None, resolution: Resolution | None = None,
        mesher: Literal["openvdb", "zmesh"] | None = None, adaptivity: float | None = None,
        reduction_factor: int | None = None, max_error: float | None = None,
        cache_option: Cache | None = None, cache_path: Path | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        scale: Sequence[float] | None = None, translate: Sequence[float] | None = None,
        unit: str | float | None = None, mesh_resolution: int = 0,
    ) -> ImportMicroscopyMeshes: ...

    @overload
    def add_channel(self, name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None) -> VolumeChannel: ...
    @overload
    def add_channel(self, name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None) -> MeshChannel: ...
    @overload
    def replace_channel(self, name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None) -> VolumeChannel: ...
    @overload
    def replace_channel(self, name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None) -> MeshChannel: ...

class Dataset:
    """Wrap the Blender objects belonging to one microscopy holder."""
    @classmethod
    def from_holder(cls, obj: Object) -> Dataset:
        """Attach to a saved or live holder without starting any reader.

        After reopening a scene, `bpy.ops.microscopynodes.restart_reader()` resumes
        RAM imports from their applied node settings. Until then the saved samples remain visible.
        """
        ...

    scene: Scene
    objects: Mapping[str, MultiChannelObject]
    def multichannel(self, name: str) -> AbstractContextManager[MultiChannelObject]: ...
    holder: Holder
    @property
    def axes(self) -> ObjectHandle | None: ...
    @property
    def slicecube(self) -> ObjectHandle | None: ...
    @property
    def volume(self) -> MultiChannelObject: ...
    @property
    def surface(self) -> MultiChannelObject: ...
    @property
    def labelmask(self) -> MultiChannelObject: ...
    @overload
    def __init__(
        self, *, name: str | None = None, cache_option: Cache = "IN_RAM",
        cache_path: Path | None = None, dynamic_scale: bool = False,
    ) -> None: ...

    @overload
    def __init__(self, data: DatasetModel | Mapping[str, Any]) -> None: ...

    @overload
    def __init__(
        self, *, channels: Sequence[SourceModel | ChannelModel], name: str | None = None,
        cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
        dynamic_scale: bool = False, slice_cube_mode: Literal["GEOMETRY", "SHADER"] = "SHADER",
    ) -> None: ...

    @overload
    def __init__(
        self, data: Path, *, name: str | None = None, resolution: Resolution | None = None,
        cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
        axes_order: str | None = None,
        volume: bool | Sequence[bool | None] | None = None,
        surface: bool | Sequence[bool | None] | None = None,
        iso_threshold: float | Sequence[float | None] | None = None,
        labelmask: bool | Sequence[bool | None] | None = None,
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self, data: Image, *, name: str | None = None, axes_order: str | None = None,
        pixel_size: PixelSize | None = None, affine: Affine | None = None,
        unit: str | float = "µm", channel_names: Sequence[str] = (),
        cache_option: Cache = "IN_RAM", cache_path: Path | None = None,
        volume: bool | Sequence[bool | None] | None = None,
        surface: bool | Sequence[bool | None] | None = None,
        iso_threshold: float | Sequence[float | None] | None = None,
        labelmask: bool | Sequence[bool | None] | None = None,
        emission: bool | Sequence[bool | None] | None = None,
        colormap: str | Colormap | Sequence[ColormapLike | Colormap | None] | None = None,
        contrast_limits: tuple[float, float] | Sequence[Contrast | None] | None = None,
        opacity: float | Sequence[float | None] | None = None,
    ) -> None: ...

    def update(self, model: DatasetModel, *, update_data: bool = True, update_settings: bool = True) -> None: ...
