import bpy

try:
    from .array_options import ArrayOption
    from . import ops
    from . import channel_list
    from . import panel
    from . import preferences
    from . import node_menus
except Exception as e:
    print(e)
    raise(e)

CLASSES = ops.CLASSES + channel_list.CLASSES + panel.CLASSES + preferences.CLASSES + [ArrayOption]


def register_collections():
    bpy.types.Scene.MiN_array_options = bpy.props.CollectionProperty(type=ArrayOption)
    bpy.types.Scene.MiN_channelList = bpy.props.CollectionProperty(type=channel_list.ChannelDescriptor)


def unregister_collections():
    for prop in ("MiN_array_options", "MiN_channelList"):
        try:
            delattr(bpy.types.Scene, prop)
        except AttributeError:
            pass
