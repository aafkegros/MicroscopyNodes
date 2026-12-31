"""Source plans and products exchanged between import preparation and Blender binding."""
from uuid import uuid4

from pydantic import BaseModel, Field

from ..io.cache.artifacts import ChannelImportModel, Products
from ..io.mesher import Backend, LabelMesher
from ..models.dataset import _Dataset
from ..models.source import SourceModel
from ..models.types import CacheOption


def default_mesher(cache_option: CacheOption) -> Backend:
    if cache_option == "IN_RAM":
        return "openvdb"
    from ..ui.preferences import addon_preferences
    return "openvdb" if addon_preferences().label_mesher == "openvdb" else "zmesh"


class SourceImport(BaseModel):
    """One source and its requested grid or label mesh, shared by every consumer."""
    data: SourceModel
    name: str
    slot: int = Field(ge=0)
    # A successful bind gives its consumers the same opening. Blender copies
    # this UUID with the sockets. Replacing one consumer creates a new opening.
    binding_id: str = Field(default_factory=lambda: uuid4().hex, exclude=True)
    # Keys describe requested products. Preparation fills the constructors and metadata.
    products: Products
    mesh_resolution: int = 0
    mesh_parameters: dict[str, int | float] = Field(default_factory=dict)
    auto_mesher: bool = True
    mesher: Backend = "zmesh"
    # Effective policy on the node. cache_path is the resolved artifact directory.
    cache_option: CacheOption = "IN_RAM"
    cache_root: str = ""
    cache_path: str = ""
    force_remaking_files: bool = False

    @classmethod
    def plan(cls, source: SourceModel, *, slot: int, name: str, cache_option: CacheOption = "IN_RAM",
             cache_root: str = "", grid: bool = True, mesh_resolution: int | None = None,
             mesher: Backend | None = None, adaptivity: float | None = None,
             reduction_factor: int | None = None, max_error: float | None = None,
             force_remaking_files: bool = False):
        """Snapshot the requested products and backend before dispatching any work."""
        products: Products = {}
        if grid:
            products["grid"] = ChannelImportModel()
        auto_mesher = mesher is None
        parameters = {}
        if mesh_resolution is not None:
            products["label_mesh"] = ChannelImportModel()
            mesher = mesher if mesher is not None else default_mesher(cache_option)
            resolved = LabelMesher(mesher, mesh_resolution, adaptivity=adaptivity,
                                   reduction_factor=reduction_factor, max_error=max_error)
            if any(value is not None for value in (adaptivity, reduction_factor, max_error)):
                parameters = resolved.parameters
        data = source.model_copy(update={"affine": [row[:] for row in source.affine]})
        return cls(data=data, slot=slot, name=name, products=products,
                   mesher=mesher or "zmesh", auto_mesher=auto_mesher,
                   mesh_resolution=mesh_resolution or 0, mesh_parameters=parameters,
                   cache_option=cache_option, cache_root=cache_root if cache_option == "PATH" else "",
                   force_remaking_files=force_remaking_files)

    def label_mesher(self) -> LabelMesher:
        return LabelMesher(self.mesher, self.mesh_resolution, **self.mesh_parameters)

    @property
    def in_ram(self) -> bool:
        return self.cache_option == "IN_RAM"

    @property
    def files_ready(self) -> bool:
        return all(product.file_backed for product in self.products.values())

    @property
    def identifier(self):
        return f"ch_id{self.slot}"


class ImportBatch(_Dataset[SourceImport]):
    """Ordered source plans with dataset defaults, placement and frame bounds."""
