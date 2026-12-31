from enum import Enum


# The surface shader must pass rays through the enclosing volume boundary.
MESH_ATTRIBUTE = "[MiN Mesh]"


class min_keys(Enum):
    HOLDER = 0
    AXES = 1
    MULTICHANNEL = 2
    SLICECUBE = 5


CACHE_OPTIONS = [
    ("IN_RAM", "Cache in RAM", "Stream visible Dask blocks for volumes and surfaces without creating files", "CON_TRANSFORM_CACHE", 3),
    ("TEMPORARY", "Cache in temporary files", "See the temporary folder in Add-on Preferences", "FILE_HIDDEN", 0),
    ("PATH", "Cache at Path", "Choose where to store the cache files", "FILE_NEW", 1),
    ("WITH_PROJECT", "Cache with Blender project", "Store the cache beside the saved .blend file", "FILE_NEW", 2),
]


LABEL_MESHERS = [
    ("auto", "Auto", "Use Dual Contouring in RAM and the preferred file mesher for files"),
    ("openvdb", "Dual Contouring", "Mesh all labels in one OpenVDB pass"),
    ("zmesh", "Marching Cubes", "Generate triangle meshes with zmesh"),
]
