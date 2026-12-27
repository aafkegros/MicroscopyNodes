# Python API

Microscopy Nodes has a scripting API that allows you to construct and edit Blender Microscopy scenes. In the core Blender is GUI-based software and is hard to completely decouple, the goal of the API is to make it easier to repeat actions, compose actions with AI, and to avoid learning (parts of) the Blender UI.

Microscopy Nodes can be imported and used as a python library. This can be done either after installing through `pip install microscopynodes` or with the addon from Blenders extension manager. This will change the `import` command:

=== "Installed with pip"
    ```python
    import microscopynodes as micn
    ```

=== "Blender Extensions platform"
    ```python
    import bl_ext.blender_org.microscopynodes as micn
    ```

=== "Local ZIP file install"
    ```python
    import bl_ext.user_default.microscopynodes as micn
    ```

=== "I can't import"
    In Blender’s Python Console, run the following to see the module names of enabled copies. Use the printed name after `import` and add `as micn`.

    ```python
    import bpy
    print([a.module for a in bpy.context.preferences.addons if a.module.endswith("microscopynodes")])
    ```


## Constructing a microscopy dataset

After loading with Microscopy Nodes we end up with a {{ svg("outliner_ob_mesh") }} Dataset, which holds and parents the axes, slice cube and one or more **MultiChannel** objects (e.g. {{ svg("outliner_ob_volume") }} | {{ svg("outliner_ob_surface") }} | {{ svg("outliner_ob_pointcloud") }} ).

Datasets can be instantiated in various means:

### With load()

We can load any supported or experimental file type through [load()](link to api reference of this function).

[comment]: <> (The current API is still wrong here. I will first work on this. It doesn't have to be called load but i like load maybe? It could also be __call__ on the Dataset object?)

=== "Load a default fluorescence image"
    ```python
    import microscopynodes as micn 
    # import bl_ext.blender_org.microscopynodes as micn 

    ds = micn.load("https://s3.embl.de/microscopynodes/RPE1_4x.zarr")
    ```

=== "Load a default EM image"
    ```python
    import microscopynodes as micn 
    # import bl_ext.blender_org.microscopynodes as micn 

    ds = micn.load("https://s3.embl.de/microscopynodes/FIBSEM_dino.zarr", emission=False)
    ```

=== "Load a numpy array"
    ```python
    import microscopynodes as micn 
    # import bl_ext.blender_org.microscopynodes as micn 
    import numpy as np

    image = np.random.rand(50, 50, 50)
    ds = micn.load(image)
    ```

This works with any path to a local file with a [supported file type](TODO file formats), or a URL to an OME-Zarr. The resulting dataset is then also [editable](./python_api.md#editing-your-dataset) after load.
We can also load Python Numpy or Dask arrays directly.

=== "Adapt visualization"    
    ```python
    import microscopynodes as micn 
    # import bl_ext.blender_org.microscopynodes as micn 

    ds = micn.load("https://s3.embl.de/microscopynodes/FIBSEM_dino.zarr", 
        colormap="viridis", 
        emission=False, 
        opacity=4, # opacity is density
        alpha_mode = "CONSTANT",
        contrast_limits = [0.1, 0.9]
    )
    ```
=== "Change metadata"    
    ```python
    import microscopynodes as micn 
    # import bl_ext.blender_org.microscopynodes as micn 

    ds = micn.load("https://s3.embl.de/microscopynodes/RPE1_4x.zarr", 
        pixel_size = [1, 1, 2], # In XYZ, a full 4x4 affine can also be given
        unit="µm",
        cache_option="PATH", # default is IN_RAM ; TEMPORARY and WITH_PROJECT
        cache_path="/path/to/local/dir", 
        resolution=0 # full resolution (higher numbers is lower static resolution), default is "dynamic"
    )
    ```
=== "Adapt multichannel visualization"    
    ```python
    import microscopynodes as micn 
    # import bl_ext.blender_org.microscopynodes as micn 

    ds = micn.load("https://s3.embl.de/microscopynodes/RPE1_4x.zarr", 
    colormap=["Blues", "Viridis", #FF0000, None], emission=[False, False, True, False], 
    opacity=[0.1,0.1,1.0,0.1])
    ```


For more control, one can also explicitly hand over a [DatasetModel](link to api) to the load() function.


### Constructing a custom multi-channel object

A lot more possible with Microscopy Nodes and Blender if you take full control of the geometry node tree. 

For this Microscopy Nodes bundles and integrates with [nodebpy](https://bradyajohnston.github.io/nodebpy/), a graphing language to build geometry and shader node trees from python.

This allows us to define the geometry node tree that Blender uses. This is organized per [channel](link to api) (the visualization output layers), and can use different [sources](link to api). 

```python
import microscopynodes as micn 

# build the holder Dataset
ds = micn.Dataset("My Dataset") 

# make a multichannel object called volume and edit its node tree
with ds.MultiChannelObject("volume") as mco: 

    # load sources (single channel imports)
    tub_source = mco.import_grid("https://s3.embl.de/microscopynodes/RPE1_4x.zarr", channel=2, name="tubulin")
    dna_source = mco.import_grid("https://s3.embl.de/microscopynodes/RPE1_4x.zarr", channel=3, name="DNA")

    # link the sources to the output channels
    mco.add_channel("Tubulin", grid=tub_source.o.grid)
    mco.add_channel("DNA", grid=dna_source.o.grid)
```

This allows for coding with complicated node setups, adapting shaders per channel and mixed sources/metadata handling. This is further documented [here](./python_geometry.md).

## Editing your Dataset

After load datasets are Blender objects, that are internally managed by Blender. This means they can be edited as normal through the GUI, through the base `bpy` library, and through the Microscopy Nodes API, which has convenience functions for working with its own objects:

```python
 import microscopynodes as micn 
# import bl_ext.blender_org.microscopynodes as micn 

ds = micn.load("https://s3.embl.de/microscopynodes/RPE1_4x.zarr")
ds.channels[0].shader.alpha_contrast = [(0.0, 0.0), (1, 1)] # don't clip any data
ds.channels[0].shader.color_contrast = [(0.2, 0.0), (0.5, 1)] # don't clip any data
ds.cahnnels[0].shader.palette = "viridis" # uses cmap ColorMapLike 

ds.channels["ab_tubulin"].pixel_size = [0.22, 0.22, 0.22] # metadata can be changed on the fly
ds.channels["ab_tubulin"].cache_option = "IN_RAM"

with ds.volume() as mco: # the existing volume multichannelobject
    # this uses the nodebpy API to threshold and multiply (TODO check this code! might be wrong)
    ds.add_channel(mco.sources["DAPI"].o.grid * (mco.sources["ab_tubulin"].o.grid > 0.05) )
```




