from ..handle_blender_structs.min_keys import min_keys
from .axes import Axes
from .holder import Holder
from .multichannel import MultiChannelObject
from .slice_cube import SliceCubeObject

OBJECT_MAP = {
    min_keys.HOLDER: Holder,
    min_keys.AXES: Axes,
    min_keys.SLICECUBE: SliceCubeObject,
}


def MinObjectFactory(min_key, obj=None):
    if min_key in (min_keys.VOLUME, min_keys.SURFACE, min_keys.LABELMASK, min_keys.CHANNELS):
        return MultiChannelObject(min_key, obj=obj)
    cls = OBJECT_MAP.get(min_key)
    if cls is None:
        raise ValueError(f"No object class defined for {min_key}")
    return cls(obj)
