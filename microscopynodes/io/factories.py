from .labelmask import LabelmaskIO
from .volume import VolumeIO


IO_MAP = {
    "grid": VolumeIO,
    "label_mesh": LabelmaskIO,
}


def DataIOFactory(product):
    cls = IO_MAP.get(product)
    if cls is None:
        raise ValueError(f"No IO class defined for {product}")
    return cls()
