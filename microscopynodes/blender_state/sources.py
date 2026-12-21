"""Read source bindings from the holder's geometry trees."""
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

import bpy

from ..data_model import SourceModel, unique_channel_name

if TYPE_CHECKING:
    from .dataset import Dataset


def source_id(node):
    return node.get("_MiN_source_id", node.name.removeprefix("IMPORT_"))


@dataclass(frozen=True, eq=False)
class ImportedSource:
    """One dataset source, potentially used by several representations."""

    dataset: "Dataset"
    identifier: str

    def __eq__(self, other):
        if not isinstance(other, ImportedSource):
            return NotImplemented
        return (self.identifier == other.identifier and
                self.dataset._require_holder().uuid == other.dataset._require_holder().uuid)

    def __hash__(self):
        return hash((self.dataset._require_holder().uuid, self.identifier))

    @property
    def import_nodes(self) -> tuple[bpy.types.Node, ...]:
        return tuple(node for node in self.dataset.sources.nodes()
                     if source_id(node) == self.identifier and not node.get("_MiN_unloaded"))

    @property
    def name(self) -> str:
        names = self.dataset.sources._names()
        if self.identifier not in names:
            raise ReferenceError(f"Source {self.identifier} is no longer bound")
        return names[self.identifier]

    def _first_node(self):
        nodes = self.import_nodes
        if not nodes:
            raise ReferenceError(f"Source {self.identifier} is no longer bound")
        return nodes[0]

    @property
    def path(self) -> str:
        return self._first_node().inputs["original_path"].default_value

    @property
    def channel_index(self) -> int:
        """Index within the original array, independent of the dataset ID."""
        return self._first_node().inputs["channel_ix"].default_value

    def matches(self, model: SourceModel) -> bool:
        return (self.path, self.channel_index) == (model.source, model.ix)


class Sources(Mapping[str, ImportedSource]):
    """Live bindings grouped by source ID and keyed by import node label."""

    def __init__(self, dataset: "Dataset"):
        self.dataset = dataset

    def nodes(self) -> Iterator[bpy.types.Node]:
        for obj in self.dataset.objects.values():
            yield from obj.import_nodes

    def by_id(self, identifier: str) -> ImportedSource | None:
        if any(source_id(node) == identifier and not node.get("_MiN_unloaded") for node in self.nodes()):
            return ImportedSource(self.dataset, identifier)
        return None

    def _names(self) -> dict[str, str]:
        names: dict[str, str] = {}
        for node in self.nodes():
            if not node.get("_MiN_unloaded"):
                key = source_id(node)
                names.setdefault(key, node.label or key)
        # Manual duplicate labels need distinct lookup keys too. Reading the
        # mapping must never rename Blender nodes.
        used: set[str] = set()
        for key, name in names.items():
            names[key] = unique_channel_name(name, used)
            used.add(names[key])
        return names

    def _entries(self):
        return {name: ImportedSource(self.dataset, key)
                for key, name in self._names().items()}

    def __getitem__(self, name: str) -> ImportedSource:
        return self._entries()[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._entries())

    def __len__(self) -> int:
        return len(self._entries())
