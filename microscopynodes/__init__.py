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

import bpy
from . import file_to_array
from . import ui


from . import min_nodes
from .min_nodes.geo_nodes import MIN_add_geometry_node_menu
from .min_nodes.shader_nodes import MIN_add_shader_node_menu, MIN_context_shader_node_menu
from .ui.preferences import addon_preferences
from .handle_blender_structs import dependent_props, props

from . import geometry
from .api import (
    Dataset, Labelmask, MeshChannel, MeshRepresentation, MeshShader, Source, Surface,
    Volume, VolumeChannel, VolumeShader, load, open,
)
from .blender_state import Scene
from .data_model import ChannelDataModel, SourceModel, ChannelVizModel, DatasetModel, SceneModel

# print('getting classes')
all_classes = (
    ui.CLASSES +
    file_to_array.CLASSES +
    min_nodes.CLASSES
)

# print(all_classes)
def _test_register():
    try:
        register()
    except Exception:
        unregister()
        register()
        pass


def register():
    # print('in register')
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
    bpy.types.NODE_MT_add.append(MIN_add_shader_node_menu)
    bpy.types.NODE_MT_add.append(MIN_add_geometry_node_menu)
    bpy.types.NODE_MT_context_menu.append(MIN_context_shader_node_menu)
    prefs = addon_preferences(bpy.context)
    try: 
        prefs.channels[0].name
    except:
        try:
            prefs.set_channels(bpy.context)
        except AttributeError:
            pass
    return

def unregister():
    from .blender_state.streams import stop_streams
    stop_streams()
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
    bpy.types.NODE_MT_add.remove(MIN_add_shader_node_menu)
    bpy.types.NODE_MT_add.remove(MIN_add_geometry_node_menu)
    bpy.types.NODE_MT_context_menu.remove(MIN_context_shader_node_menu)
