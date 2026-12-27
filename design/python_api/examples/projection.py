"""Read a volume grid in a separate surface tree and color its mesh."""
import numpy as np

# Blender Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# Python with a local checkout (use this import instead)
# import microscopynodes as micn

mg = micn.nodes.geometry


def specimen() -> np.ndarray:
    z, y, x = np.ogrid[-8:9, -32:33, -32:33]
    radius_sq = (4 * z) ** 2 + y**2 + x**2
    nucleus = radius_sq <= 20**2
    signal = np.exp(-((4 * z) ** 2 + y**2 + (x - 18) ** 2) / 180)
    return np.stack([nucleus, signal]).astype("float32")


model = micn.DatasetModel.from_array(
    specimen(), axes_order="czyx", channel_names=["Nucleus", "Signal"],
    pixel_size=(0.1, 0.1, 0.4), colormap=["cyan", "magma"],
    surface=[True, None], iso_threshold=[.5, None], volume=[False, None],
)
ds = micn.Dataset(model)
assert ds.volume.exists and ds.surface.exists

with ds.surface() as surface:
    source = ds.volume.channels["Signal"]
    outline = surface.channels["Nucleus"]
    assert isinstance(source, micn.VolumeChannel) and isinstance(outline, micn.MeshChannel)
    signal = surface.read_grid(source)
    assert ds.holder is not None
    projected = mg.ProjectGridToMesh(
        grid=signal, mesh=outline.mesh, holder=ds.holder.object,
        distance=0.5, samples=12, direction="Both", name="signal_mean",
    )
    # Reuse the signal palette on the projected mesh.
    style = model.channels[1].viz.mesh_shader
    style.attribute = "signal_mean"
    nucleus = surface.replace_channel(
        "Nucleus", mesh=projected.o.mesh,
        shader=style,
    )
    # Keep the original threshold and add two controls to the same modifier panel.
    nucleus.expose_input("Distance", projected.i.distance, min_value=0.)
    nucleus.expose_input("Samples", projected.i.samples, min_value=1)
