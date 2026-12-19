"""Live Blender handles. Only editors publish connections to a bundle."""
from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Literal
from bpy.types import Scene as BlenderScene
from bpy.types import GeometryNodeTree, Material, Node, Object
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket
from .geometry import ImportMicroscopyVolume
from .models import Cache, ChannelModel, DatasetModel, Path
from .shader import MeshBranch, MeshShader, VolumeBranch, VolumeShader

class Scene:
    """Live scene-wide placement controls shared by all holders."""
    scene: BlenderScene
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

class _Channel:
    @property
    def import_node(self) -> Node | None: ...
    @property
    def source_id(self) -> str | None: ...
    @property
    def shader_slot(self) -> int | None: ...
    @property
    def identifier(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def source(self) -> ChannelModel | None:
        """Optional source for defaults. Derived outputs may have no single source."""
        ...
    @property
    def included(self) -> bool | None:
        """Current import control, or None for a derived output or computed link."""
        ...
    visible: bool

class VolumeChannel(_Channel):
    shader: VolumeBranch
    @property
    def grid(self) -> FloatSocketGrid:
        """Upstream socket feeding this bundle entry, including processing."""
        ...

class MeshChannel(_Channel):
    shader: MeshBranch
    @property
    def mesh(self) -> GeometrySocket: ...

class _Representation(ObjectHandle):
    """Lazy handle. Entering the first edit creates its Blender resources."""
    @property
    def exists(self) -> bool:
        """Whether the representation already has a Blender object."""
        ...
    material: Material
    node_tree: GeometryNodeTree
    @property
    def bundle_socket(self) -> BundleSocket: ...

class Volume(_Representation):
    bundle: Mapping[str, VolumeChannel]
    def __call__(self) -> AbstractContextManager[VolumeEdit]: ...
    def edit(self) -> AbstractContextManager[VolumeEdit]: ...

class MeshRepresentation(_Representation):
    bundle: Mapping[str, MeshChannel]
    def __call__(self) -> AbstractContextManager[MeshEdit]: ...
    def edit(self) -> AbstractContextManager[MeshEdit]: ...

class _GeometryEdit:
    @property
    def dataset(self) -> Dataset: ...
    node_tree: GeometryNodeTree
    def read_grid(self, channel: VolumeChannel) -> FloatSocketGrid:
        """Read a published named grid into this tree in holder space."""
        ...

class _GridImport:
    def import_grid(
        self, source: ChannelModel, *, name: str | None = None,
    ) -> ImportMicroscopyVolume:
        """Register a new source if necessary and reuse its local pre-slice import."""
        ...

class VolumeEdit(_GeometryEdit, _GridImport):
    bundle: Mapping[str, VolumeChannel]
    def add_channel(
        self, name: str, *, grid: FloatSocketGrid,
        source: ChannelModel | None = None, shader: VolumeShader | None = None,
    ) -> VolumeChannel: ...
    def replace_channel(
        self, name: str, *, grid: FloatSocketGrid, shader: VolumeShader | None = None,
    ) -> VolumeChannel:
        """Keep identity, slot and existing shading unless a new style is supplied."""
        ...

class MeshEdit(_GeometryEdit):
    bundle: Mapping[str, MeshChannel]
    def add_channel(
        self, name: str, *, mesh: GeometrySocket,
        source: ChannelModel | None = None, shader: MeshShader | None = None,
    ) -> MeshChannel: ...
    def replace_channel(
        self, name: str, *, mesh: GeometrySocket, shader: MeshShader | None = None,
    ) -> MeshChannel: ...

class SurfaceEdit(MeshEdit, _GridImport): ...

class Surface(MeshRepresentation):
    def __call__(self) -> AbstractContextManager[SurfaceEdit]: ...
    def edit(self) -> AbstractContextManager[SurfaceEdit]: ...

class Dataset:
    """Live view of the sources and representations on a Blender holder."""
    @classmethod
    def from_holder(cls, obj: Object) -> Dataset:
        """Attach to a microscopy holder in the current scene without importing data."""
        ...

    scene: Scene
    model: DatasetModel | None
    channels: Mapping[str, ChannelModel]
    holder: ObjectHandle
    axes: ObjectHandle
    slicecube: ObjectHandle
    @property
    def volume(self) -> Volume: ...
    @property
    def surface(self) -> Surface: ...
    @property
    def labelmask(self) -> MeshRepresentation: ...
    def __init__(
        self, name: str = "Microscopy Dataset", *, cache_option: Cache = "IN_RAM",
        cache_path: Path | None = None, dynamic_scale: bool = False,
    ) -> None:
        """Create an editable holder without computing bounds or reading data."""
        ...
    def add_channel(self, channel: ChannelModel) -> ChannelModel: ...
    def set_state(self, dataset_model: DatasetModel, update_data: bool = True, update_settings: bool = True) -> None: ...
    def add_source(self, source: ChannelModel, *, name: str | None = None) -> ChannelModel:
        """Return the dataset-local source without publishing a visualization."""
        ...
