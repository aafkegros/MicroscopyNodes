# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTIBILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

# Parts of this are based on or taken from Brady Johnston's MolecularNodes
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTIBILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Load and visualize microscopy data in Blender.

`Dataset(path)` and `Dataset(array)` create Blender objects with default channels.
Use `DatasetModel` to inspect or adjust a configuration before passing it to
`Dataset(model)`. Use `Dataset.from_holder(holder)` to work with an existing scene.

Inside `with ds.multichannel("Cells") as obj:`, use `recipes` for standard
channels or combine `obj.import_grid()`, nodebpy and `obj.add_channel()` for
custom geometry. The `nodes.geometry` and `nodes.shader` namespaces provide
typed node groups for geometry and material trees.
"""

import bpy
from . import file_to_array
from . import ui


from .ui.preferences import addon_preferences
from .handle_blender_structs import dependent_props, props

from . import nodes
from .nodes.geometry.import_node import MicroscopyVolumeNode as _VolumeNode
from . import api, recipes
from .api import *  # Re-export the same typed API in either Blender namespace.

__all__ = [*api.__all__, "nodes", "recipes", "register", "unregister"]


def __dir__() -> list[str]:
    return sorted(__all__)


# print('getting classes')
all_classes = (
    ui.CLASSES +
    file_to_array.CLASSES +
    ui.node_menus.CLASSES
)

# print(all_classes)
def _test_register():
    try:
        register()
    except Exception:
        unregister()
        register()
        pass


def register() -> None:
    """Register Microscopy Nodes with Blender once per standalone Python session.

    Call before constructing datasets with the standalone package. Blender registers enabled
    extensions automatically.
    """
    if not _VolumeNode.is_registered:
        bpy.utils.register_class(_VolumeNode)
    for op in all_classes:
        try:
            # print(op)
            bpy.utils.register_class(op)
        except Exception as e:
            # print(op, e)
            pass
    props.register_scene_props()
    dependent_props.register_scene_props()
    bpy.types.Scene.MiN_array_options = bpy.props.CollectionProperty(type=file_to_array.ArrayOption)
    bpy.types.Scene.MiN_channelList = bpy.props.CollectionProperty(type=ui.channel_list.ChannelDescriptor)
    ui.node_menus.register()
    prefs = addon_preferences(bpy.context)
    try: 
        prefs.channels[0].name
    except:
        try:
            prefs.set_channels(bpy.context)
        except AttributeError:
            pass
    return

def unregister() -> None:
    """Stop RAM streams and remove Microscopy Nodes controls, properties and handlers from Blender.

    Call when finished with a standalone session. Blender handles cleanup when disabling the
    extension.
    """
    from .blender_state.streams import stop_streams
    stop_streams()
    ui.node_menus.unregister()
    for prop in ("MiN_array_options", "MiN_channelList"):
        try:
            delattr(bpy.types.Scene, prop)
        except AttributeError:
            pass
    dependent_props.unregister_scene_props()
    props.unregister_scene_props()
    for op in all_classes:
        try:
            bpy.utils.unregister_class(op)
        except Exception as e:
            # print(op, e)
            pass
    if _VolumeNode.is_registered:
        bpy.utils.unregister_class(_VolumeNode)
