# Materials and shaders

## Adjust a single channel

Select the {{ svg("outliner_ob_volume") }} **Volume** object and open the {{ svg("workspace") }} **Shading** workspace. Each channel has its own frame in the same material. For a channel called `Signal`, try changing the upper ramp first.

```python
signal = ds.volume.channels["Signal"].shader
signal.colormap = "inferno"
signal.contrast_limits = (0.1, 0.8)
signal.alpha_limits = (0.05, 0.9)
signal.opacity = 0.7
```

![Color Contrast Limits and Alpha Limits in a volume channel](<figures/full channel volume shader with both sliders.png>)

The upper ramp sets which intensities receive the first and last colors. The lower ramp controls transparency. For more control, pass a list of `(position, value)` pairs. This curve gives an intensity of 0.25 the middle color of the palette.

```python
signal.contrast_limits = [(0.0, 0.0), (0.25, 0.5), (1.0, 1.0)]
```

These positions refer to the displayed grid. See [Adjust color, contrast, and opacity](tutorials/visualization.md) for the corresponding Blender controls and [Signed intensities](python_examples.md#signed-intensities) to put zero at the center of a diverging palette.

## Electron microscopy

For a greyscale scattering volume, turn off emission and choose **Constant Alpha**. This script uses the [FIB-SEM image](https://s3.embl.de/microscopynodes/FIBSEM_dino.zarr) and adds a sun lamp so the volume is lit. Adjust `opacity` to change its density. See also [Visualize dense EM data](tutorials/dense_em.md).

[Download dino_em.py](examples/remote/dino_em.py){download}

```python
--8<-- "design/python_api/examples/remote/dino_em.py"
```

## Signed intensities and RGB

For a [diverging colormap](python_examples.md#signed-intensities), measure the minimum and maximum in NumPy before loading. The script separates the range stored in the grid from the range covered by the colors. A middle stop places zero at the neutral color even when the data range is asymmetric.

For [RGB images](python_examples.md#linear-rgb), choose one white value for all three channels, for example 255 for an 8-bit image. Normalizing each channel separately changes the color balance. The script combines the components in the material and can convert sRGB to linear values.

## Create a standalone shader group

After [importing Microscopy Nodes](python_running.md#which-import-do-i-use), use `micn.nodes.shader` in a nodebpy shader tree.

```python
from nodebpy import TreeBuilder

ms = micn.nodes.shader

with TreeBuilder.shader("Channel shading") as tree:
    intensity = tree.inputs.float("Intensity", 0.5)
    alpha = ms.VolumeAlpha(value=intensity)
    shading = ms.MicroscopyShading(
        alpha=alpha.o.alpha,
        alpha_intensity_coupling=alpha.o.alpha_intensity_coupling,
    )
    shading.o.shader >> tree.outputs.shader("Shader")
```

Use `ms.AddShaders.create_group(4)` to retrieve the definition of a four-input group. See the [shader socket reference](api/shader.md) for all groups.

## Build a shader from sockets

Use `micn.nodes.shader` in a channel edit or any active `TreeBuilder.shader` context. The functions build nodes in that tree. You choose where to connect the resulting shader.

```python
ms = micn.nodes.shader

channel = ds.volume.channels["Signal"]
with channel.shader.edit() as branch:
    result = ms.volume_shader(
        intensity=branch.intensity, colormap="coolwarm",
        contrast_limits=[(0., 0.), (.45, .5), (1., 1.)],
        alpha_limits=(.1, .9), opacity=.6, emission=False,
    )
    branch.output = result.shader
```

The contrast curve maps normalized intensity to a position on the colormap. The alpha ramp uses the original intensity independently. Choose `alpha_mode="Constant Alpha"` for constant transparency. The returned `VolumeShaderNodes` exposes `contrast`, `alpha_ramp`, `volume_alpha`, `color_lut` and `shading` as nodebpy nodes. For example, `result.color_lut.node.color_ramp` is the live Blender ramp.

For a mesh, feed a scalar such as a projected signal into `ms.mesh_shader(intensity, colormap="viridis")`. The returned `MeshShaderNodes` exposes `color_lut`, `principled` and the `shader` output. Assigning that output in a mesh channel edit retains the channel’s geometry filter.

Replacing an output keeps the original nodes in the material. The channel’s standard controls still target those original nodes. Use the returned handles to edit a custom path. To change only the existing style, use `channel.shader.apply(micn.VolumeShader(...))` or the corresponding `MeshShader`.

To display a histogram, pass bin counts to `ms.draw_histogram(counts)` in a shader context or supply `tree=material.node_tree` outside it. Use `ms.set_histogram(display, counts)` to update the returned Blender Float Curve in place. See the [complete Blender example](python_examples.md#build-shaders-from-sockets).
