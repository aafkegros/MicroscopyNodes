"""Opt-in EM settings for one file channel using the shared live shader controls."""
from cmap import Colormap
import microscopynodes as micn


def open_em(path: str, density: float = 1.0) -> micn.Dataset:
    if not 0 <= density <= 1000:
        raise ValueError("Choose density in [0, 1000]")
    model = micn.DatasetModel.from_file(path)
    model.channels = model.channels[:1]
    channel = model.channels[0]
    channel.viz.volume = True
    channel.viz.surface = channel.viz.labelmask = False
    channel.viz.emission = False
    channel.viz.cmap = Colormap(["black", "white"])
    ds = micn.load(model)
    output = next(iter(ds.volume.bundle.values()))
    output.shader.apply(micn.VolumeShader(
        alpha_mode="Constant Alpha", alpha_limits=(0., 1.), opacity=density / 10,
        contrast_limits=(0., 1.), emission=False,
    ))
    return ds
