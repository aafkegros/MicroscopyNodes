"""Live Blender handles. Graph operations require an active editing context."""
from collections.abc import Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any, Generic, Literal, Self, TypeVar, overload
from numpy import ndarray
from bpy.types import Scene as BlenderScene
from bpy.types import GeometryNodeTree, Material, Node, NodeSocket, NodeTreeInterfacePanel, NodeTreeInterfaceSocket, Object
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket, Socket
from .nodes.geometry import ImportMicroscopyVolume, ImportMicroscopyMeshes
from .models import Affine, Image, PixelSize, Cache, ChannelModel, ChannelVizModel, SourceModel, DatasetModel, Path, SceneModel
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
    def source(self) -> ImportMicroscopyVolume | ImportMicroscopyMeshes | None:
        """Live source binding. Derived outputs may have no single source."""
        ...
    @property
    def included(self) -> bool | None:
        """Current import control, or None for a derived output or computed link."""
        ...
    visible: bool

class VolumeChannel(_Channel):
    @property
    def import_node(self) -> ImportMicroscopyVolume | None: ...
    shader: VolumeBranch
    @property
    def grid(self) -> FloatSocketGrid:
        """Upstream socket feeding this bundle entry, including processing."""
        ...

class MeshChannel(_Channel):
    @property
    def import_node(self) -> ImportMicroscopyVolume | ImportMicroscopyMeshes | None: ...
    shader: MeshBranch
    @property
    def mesh(self) -> GeometrySocket: ...

_ChannelT = TypeVar("_ChannelT", MeshChannel, VolumeChannel)

class MultiChannelObject(ObjectHandle, Generic[_ChannelT]):
    """Lazy handle. Entering the first edit creates its Blender resources."""
    @property
    def exists(self) -> bool:
        """Whether the representation already has a Blender object."""
        ...
    def __init__(self, obj: Object) -> None: ...
    @property
    def sources(self) -> Mapping[str, ImportMicroscopyVolume | ImportMicroscopyMeshes]: ...
    material: Material
    node_tree: GeometryNodeTree
    @property
    def bundle_socket(self) -> BundleSocket: ...

    @overload
    def __call__(self) -> AbstractContextManager[Self]: ...
    @overload
    def __call__(self: MultiChannelObject[VolumeChannel], name: str) -> AbstractContextManager[MultiChannelObject[VolumeChannel]]: ...
    def edit(self) -> AbstractContextManager[Self]: ...
    @property
    def dataset(self) -> Dataset: ...
    def sort_channel_inputs(self) -> None: ...
    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        """Read a named grid into this tree in holder space."""
        ...

    @property
    def is_volume(self) -> bool: ...
    @property
    def local_name(self) -> str: ...
    @property
    def bundle(self) -> Mapping[str, _ChannelT]: ...
    @overload
    def import_grid(self, source: SourceModel, *, name: str | None = None) -> ImportMicroscopyVolume: ...

    @overload
    def import_grid(
        self, source: Path, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, resolution: int | None = None,
    ) -> ImportMicroscopyVolume: ...

    @overload
    def import_grid(
        self, source: Image, *, channel: int = 0, name: str | None = None,
        axes_order: str | None = None, pixel_size: PixelSize | None = None,
        affine: Affine | None = None, scale: Sequence[float] | None = None,
        translate: Sequence[float] | None = None, unit: str | float = "µm",
    ) -> ImportMicroscopyVolume: ...

    @overload
    def add_channel(self: MultiChannelObject[VolumeChannel], name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None) -> VolumeChannel: ...
    @overload
    def add_channel(self: MultiChannelObject[MeshChannel], name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None) -> MeshChannel: ...
    @overload
    def replace_channel(self: MultiChannelObject[VolumeChannel], name: str, *, grid: FloatSocketGrid,
                    shader: VolumeShader | None = None) -> VolumeChannel: ...
    @overload
    def replace_channel(self: MultiChannelObject[MeshChannel], name: str, *, mesh: GeometrySocket,
                    shader: MeshShader | None = None) -> MeshChannel: ...

class Dataset:
    """Live view of the sources and representations on a Blender holder."""
    @classmethod
    def from_holder(cls, obj: Object) -> Dataset:
        """Attach to a microscopy holder in the current scene without importing data."""
        ...

    scene: Scene
    objects: Mapping[str, MultiChannelObject[VolumeChannel] | MultiChannelObject[MeshChannel]]
    def mesh(self, name: str) -> AbstractContextManager[MultiChannelObject[MeshChannel]]: ...
    holder: Holder
    axes: ObjectHandle | None
    slicecube: ObjectHandle | None
    @property
    def volume(self) -> MultiChannelObject[VolumeChannel]: ...
    @property
    def surface(self) -> MultiChannelObject[MeshChannel]: ...
    @property
    def labelmask(self) -> MultiChannelObject[MeshChannel]: ...
    def __init__(
        self, name: str = "Microscopy Dataset", *, cache_option: Cache = "IN_RAM",
        cache_path: Path | None = None, dynamic_scale: bool = False,
    ) -> None:
        """Create an editable holder without computing bounds or reading data."""
        ...
    def add_channel(self, channel: SourceModel | ChannelModel, *, viz: ChannelVizModel | None = None) -> ImportMicroscopyVolume | ImportMicroscopyMeshes: ...
    def add_channels(self, channels: Iterable[SourceModel | ChannelModel]) -> list[ImportMicroscopyVolume | ImportMicroscopyMeshes]: ...
    def update(self, model: DatasetModel, *, update_data: bool = True, update_settings: bool = True) -> None: ...
