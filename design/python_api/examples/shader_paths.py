"""Build a volume shader from a channel and a mesh shader on an ordinary Blender object."""
import bpy
import numpy as np
from nodebpy import TreeBuilder, shader as s

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

ms = micn.nodes.shader

# A pair of intensity peaks. Connect one new path to the existing channel.
z, y, x = np.ogrid[-12:13, -24:25, -24:25]
data = (np.exp(-((x - 9)**2 + y**2 + z**2) / 80)
        + .6 * np.exp(-((x + 9)**2 + y**2 + z**2) / 60)).astype("float32")
ds = micn.add_image(data, channel_names=["Signal"])
channel = ds.volume.channels["Signal"]
with channel.shader.edit() as edit:
    volume = ms.volume_shader(
        intensity=edit.intensity, colormap="inferno",
        contrast_limits=[(0., 0.), (.4, .65), (1., 1.)],
        alpha_limits=(.08, .95), opacity=.6,
    )
    edit.output = volume.shader

# An ordinary mesh material takes a scalar attribute from the geometry.
bpy.ops.mesh.primitive_uv_sphere_add(location=(3, 0, 0))
sphere = bpy.context.object
assert sphere is not None
mesh = sphere.data
assert isinstance(mesh, bpy.types.Mesh)
values = np.array([(v.co.z + 1) / 2 for v in mesh.vertices], dtype="float32")
attribute = mesh.attributes.new("height", "FLOAT", "POINT")
attribute.data.foreach_set("value", values)
material = bpy.data.materials.new("Height")
material.use_nodes = True
mesh.materials.append(material)
assert material.node_tree is not None
with TreeBuilder.shader(material.node_tree, clear=True, arrange=None):
    height = s.Attribute(attribute_name="height")
    surface = ms.mesh_shader(height.o.factor, colormap=["navy", "white", "firebrick"], emission=False)
    output = s.MaterialOutput(surface=surface.shader)
    height.node.location = (-700, 0)
    surface.color_lut.node.location = (-450, 0)
    surface.principled.node.location = (-100, 0)
    output.node.location = (250, 0)
    counts, _ = np.histogram(values, bins=32)
    histogram = ms.draw_histogram(counts, location=(-450, 300), width=300)

# Reuse the same display node if you later change the binning.
ms.set_histogram(histogram, np.histogram(values, bins=16)[0])
