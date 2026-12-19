"""Read access to the default representations of a loaded dataset."""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Generic, TypeVar

import bpy
from nodebpy.builder import BundleSocket, FloatSocketGrid, GeometrySocket

from ..blender_state import DatasetState, Scene
from ..data_model import ChannelModel, DatasetModel
from ..handle_blender_structs.node_handling import get_modifier_input_socket, get_socket


@dataclass(frozen=True)
class _Channel:
    source: ChannelModel
    _representation: "_Representation"

    @property
    def name(self) -> str:
        return self._input.name

    @property
    def identifier(self) -> str:
        return self.source.identifier

    @property
    def visible(self) -> bool:
        obj = self._representation._object
        switch = get_socket(obj.node_group, self.source, min_type="SWITCH")
        return bool(get_modifier_input_socket(obj.gn_mod, switch))

    @property
    def _input(self):
        return self._representation._object.channel_bundle_input(self.source)

    @property
    def _upstream(self):
        if not self._input.is_linked:
            raise RuntimeError(f"Bundle entry {self.name!r} is disconnected")
        return self._input.links[0].from_socket


class VolumeChannel(_Channel):
    @property
    def grid(self) -> FloatSocketGrid:
        return FloatSocketGrid(self._upstream)


class MeshChannel(_Channel):
    @property
    def mesh(self) -> GeometrySocket:
        return GeometrySocket(self._upstream)


Channel = TypeVar("Channel", bound=_Channel)


class _Representation(Generic[Channel]):
    def __init__(self, state: DatasetState, kind: str, channel_type: type[Channel]):
        self._state = state
        self._kind = kind
        self._channel_type = channel_type

    @property
    def exists(self) -> bool:
        return getattr(self._state, self._kind) is not None

    @property
    def _object(self):
        if not self.exists:
            raise RuntimeError(f"This dataset has no {self._kind} representation")
        return getattr(self._state, self._kind)

    @property
    def object(self) -> bpy.types.Object:
        return self._object.object

    @property
    def material(self) -> bpy.types.Material:
        return self.object.data.materials[0]

    @property
    def node_tree(self) -> bpy.types.GeometryNodeTree:
        return self._object.node_group

    @property
    def bundle_socket(self) -> BundleSocket:
        return BundleSocket(self.node_tree.nodes["Channel Bundle"].outputs["Bundle"])

    @property
    def bundle(self) -> Mapping[str, Channel]:
        entries = {}
        if self.exists:
            for source in self._state.model.channels:
                if self._object.ch_present(source):
                    channel = self._channel_type(source, self)
                    entries[channel.name] = channel
        return MappingProxyType(entries)


class Volume(_Representation[VolumeChannel]):
    """Volume grids and their shared material."""


class MeshRepresentation(_Representation[MeshChannel]):
    """Surface or label meshes and their shared material."""


class Dataset:
    """Live result of open() or load(). Source channels and outputs are separate."""

    def __init__(self, state: DatasetState):
        self._state = state
        self.scene: Scene = state.scene
        self.holder = state.holder
        self.axes = state.axes
        self.slicecube = state.slicecube
        self.volume = Volume(state, "volume", VolumeChannel)
        self.surface = MeshRepresentation(state, "surface", MeshChannel)
        self.labelmask = MeshRepresentation(state, "labelmask", MeshChannel)

    @property
    def model(self) -> DatasetModel:
        return self._state.model

    @property
    def channels(self) -> Mapping[str, ChannelModel]:
        return MappingProxyType({ch.name: ch for ch in self.model.channels})
