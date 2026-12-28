"""Dataset panel, import operators and Blender property registration."""
from .array_options import ArrayOption
from . import operators, channels, panel, preferences, node_menus, properties

CLASSES = operators.CLASSES + channels.CLASSES + panel.CLASSES + preferences.CLASSES + [ArrayOption]
