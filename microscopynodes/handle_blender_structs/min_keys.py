from enum import Enum


# The surface shader must pass rays through the enclosing volume boundary.
MESH_ATTRIBUTE = "[MiN Mesh]"


class min_keys(Enum):
    HOLDER = 0
    AXES = 1
    MULTICHANNEL = 2
    SLICECUBE = 5
