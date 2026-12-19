"""Read a volume grid in a separate surface tree and color its mesh."""
import microscopynodes as micn
from microscopynodes.nodes import geometry as mg
from sample import specimen

model = micn.DatasetModel.from_image(
    specimen(), channel_axis=0, channel_names=["Nucleus", "Signal"],
    scale=(0.4, 0.1, 0.1),
)
model.channels[0].viz.surface = True
model.channels[0].viz.volume = False
ds = micn.load(model)
assert ds.volume.exists and ds.surface.exists

with ds.surface() as surface:
    signal = surface.read_grid(ds.volume.bundle["Signal"])
    projected = mg.ProjectGridToMesh(
        grid=signal, mesh=surface.bundle["Nucleus"].mesh, holder=ds.holder.object,
        distance=0.5, samples=12, direction="Both", name="signal_mean",
    )
    surface.replace_channel(
        "Nucleus", mesh=projected.o.mesh,
        shader=micn.MeshShader(attribute="signal_mean", colormap="magma"),
    )
