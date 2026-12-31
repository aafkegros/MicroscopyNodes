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
from . import ui


from .ui.preferences import addon_preferences

from . import nodes
from .nodes.geometry.import_node import MicroscopyVolumeNode as _VolumeNode, MicroscopyLabelmaskNode as _LabelNode
from . import api, recipes
from .io.readers import zarr as _zarr_reader
from .api import *  # Re-export the same typed API in either Blender namespace.

# Consult the live preference even for model construction before register().
_zarr_reader.online_access = lambda: bpy.app.online_access

__all__ = [*api.__all__, "nodes", "recipes", "register", "unregister"]


def __dir__() -> list[str]:
    return sorted(__all__)


all_classes = ui.CLASSES + ui.node_menus.CLASSES


def _test_register():
    try:
        register()
    except Exception:
        unregister()
        register()


def register() -> None:
    """Register Microscopy Nodes with Blender once per standalone Python session.

    Call before constructing datasets with the standalone package. Blender registers enabled
    extensions automatically.
    """
    if not _LabelNode.is_registered:
        bpy.utils.register_class(_LabelNode)
    if not _VolumeNode.is_registered:
        bpy.utils.register_class(_VolumeNode)
    for op in all_classes:
        try:
            bpy.utils.register_class(op)
        except Exception:
            pass
    ui.properties.register_scene_props()
    ui.node_menus.register()
    prefs = addon_preferences(bpy.context)
    try:
        prefs.channels[0].name
    except:
        try:
            prefs.set_channels(bpy.context)
        except AttributeError:
            pass


def unregister() -> None:
    """Stop RAM streams and remove Microscopy Nodes controls, properties and handlers from Blender.

    Call when finished with a standalone session. Blender handles cleanup when disabling the
    extension.
    """
    from .streaming.handlers import stop_streams
    stop_streams()
    ui.node_menus.unregister()
    ui.properties.unregister_scene_props()
    for op in all_classes:
        try:
            bpy.utils.unregister_class(op)
        except Exception:
            pass
    if _LabelNode.is_registered:
        bpy.utils.unregister_class(_LabelNode)
    if _VolumeNode.is_registered:
        bpy.utils.unregister_class(_VolumeNode)
