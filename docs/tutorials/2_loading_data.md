# Load microscopy data

Microscopy Nodes uses the same loading workflow for fluorescence, dense EM, segmentations, and time series. What changes is the representation and visualization chosen for each channel.

{{ youtube("CsunbIn3ABw", 560, 315) }}

## 1. Point to your data

1.	[Delete](./1_start.md#deleting-objects) everything in the scene with `A` and `X`

2.	In the {{ svg("scene_data") }}  Scene Properties panel, find the **{{ svg("microscopy_nodes") }} Microscopy Nodes** panel. 
3. Enter a local file or folder path, or paste an OME-Zarr URL. Use the file explorer {{ svg("file_folder") }} to select local files.

    - **TIFF** supports `.tif` and `.tiff`, including ImageJ files.
    - **OME-Zarr** supports local folders and remote URLs.
    - **MRC** supports real-valued maps and stacks (`.mrc`, `.map`, `.ccp4`, `.rec`, `.st`, `.mrcs`). Voxel sizes are in ångströms. Microscopy Nodes treats sections in `.mrcs` as frames and sections in ordinary `.mrc` maps as depth. You can edit the axis order.
    - **BigDataViewer** accepts a local `.xml` descriptor or its `.h5` or `.hdf5` file. Keep the matching XML alongside the HDF5 file for setup names and physical voxel sizes. Without XML, check the voxel sizes manually. Each setup becomes a channel on the same grid. The importer does not apply view registrations or stitch tiles.
    - **Nikon ND2** supports local, single-position `.nd2` images, including Z stacks, time series and multiple channels. RGB images appear as red, green and blue channels. Check the voxel sizes in µm if the file lacks calibration. For multi-position acquisitions, export a single position first.
    - **Imaris** reads the image pyramid in `.ims`, including channel names, timepoints and physical extents.

For BigDataViewer and Imaris, use the resolution menu to choose a native level.

{{ svg("error") }} With OME-Zarr URLs/folders, **copy the address directly** into the field. OME-Zarr links are not clickable. If the metadata does not populate, check out our tips for [troubleshooting OME-Zarr](./ome_zarr_troubleshooting.md).

Microscopy Nodes reads fresh metadata whenever you enter a source path.
If a dataset changes at the same URL, re-enter the URL to update the panel.
Use **Reload** with **Update Data** to replace the displayed voxels.

!!! example "Example OME-Zarr datasets:"
    - [https://s3.embl.de/microscopynodes/RPE1_4x.zarr](https://s3.embl.de/microscopynodes/RPE1_4x.zarr) ; Showing expansion microscopy of an RPE1 cell with cytoskeletal elements stained
    - [https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr) ; Showing a dinoflagellate FIB-SEM dataset with segmentations
    - The [Image Data Resource OME-Zarr archive](https://idr.github.io/ome-ngff-samples/). Some may [not work](./ome_zarr_troubleshooting.md).

## 2. Select scale *(optional)*

**Cache in RAM** starts with **Dynamic Data Scale**. Choose a specific scale
for a fixed resolution. Switching to file storage hides Dynamic Data Scale
and selects the smallest scale. Switching back restores Dynamic Data Scale.

If the source data is larger than **1 GiB per timepoint**, Microscopy Nodes automatically offers additional downscaled versions. This applies to both **TIFF** and **OME-Zarr** sources. For OME-Zarr, any multiscale levels already stored in the source are shown as well.

![example scales](<../figures/tutorials/Screenshot 2025-07-02 at 18.07.14.png>)

For larger datasets, check out the [large data tutorial](./large_data.md).

### Data Storage

Once the source is ready, choose **Data Storage** directly below **Scale**. The RAM controls and custom cache path appear under **On load**, below the **Load** button.

- Temporary
  > Puts the data in a temporary file, you can check the temporary path in the [preferences](./preferences.md)
- Path
  > Gives a field to put in a location.
- With Project
  > Will create a folder next to the project location. Requires that the project is saved

- Cache in RAM (default)
  > Streams Dask blocks for volumes and surfaces directly into Blender. No VDB or histogram files are created.

### Cache in RAM

For a fresh import, leave Reload empty and deselect label masks.

**Dynamic Data Scale** selects the finest native level whose visible chunks
fit the shared RAM budget, even when the data is finer than the screen can
display. Zooming in can free enough space for a finer level. With culling off,
the entire dataset must fit. Lower **Shared RAM Limit** if navigation feels slow.

If no native level fits, the reader samples the coarsest level at intervals
of 2, 4, 8 and so on. This also works for single-resolution TIFF and Zarr
images. Sampling stays aligned as you pan, but can miss fine structures.
**Static Scale** keeps the chosen scale fixed while still applying culling
and the RAM limit.

* **Shared RAM Limit (MiB)** sets one estimated streaming budget for all
  RAM imports. Each dataset gets
  an equal share, split equally among its enabled channels. For example, ten
  datasets get about 51.2 MiB each at the default 512 MiB.
  Adding or removing a dataset adjusts the shares automatically. A quarter
  of each share is reserved for recently used blocks.
  The reader reduces the Dask batch size so that the dense volume buffers and
  the full source chunks being decoded fit the remaining estimate. Blender,
  Dask task overhead, generated surfaces and GPU allocations can use additional
  memory. When no level fits, the grid clears until you zoom in or raise the limit.
* **RAM Culling** lives in the Microscopy Nodes add-on preferences.
  **Automatic** (default) follows the largest 3D viewport in the loading window,
  including rendered shading. With no visible viewport, streaming continues
  across the full extent within the RAM budget. Culling resumes automatically
  when a viewport returns. Still and animation renders use the active camera,
  its clip planes and the output resolution for each frame. Background imports
  start with the whole dataset within budget. **Camera** follows the camera
  even while editing. **Off** disables camera and viewport culling.
* **Cull by Slice Cube** is optional. Enable it below the RAM limit to skip
  chunks outside each dataset’s Slice Cube. Moving, rotating or scaling the
  cube updates the selection for both volumes and surfaces. It also works
  with view culling set to **Off**. The shader or Geometry Nodes still clips
  the exact boundary inside the selected chunks.

The RAM controls apply live to active RAM imports. Moving the view selects
intersecting source blocks before Dask computes them. Whole chunks are read
at boundaries. Remote imports and reloads read channels together in the
shared worker. Dynamic Data Scale reads the target resolution directly
on the first load and on reload. Static Scale stays on its chosen level.

All datasets queue interactive reads
in one shared Python process using Blender's bundled interpreter. Each
dataset keeps only its latest requested view. A superseded read goes to
the back of the queue. The worker can read overlapping views from multiple
datasets together. It caches decoded blocks before selecting channels and
sampling strides. Compatible views of the same local data can reuse these
blocks across datasets. Dask schedules missing blocks together, up to 32 blocks per batch. For HTTP and S3
sources, up to 16 tasks can run at once across all selected channels, even
when only one channel is enabled. Local reads use up to four tasks.
The worker transfers the
changed channels in one shared memory buffer. The holder updates once when
the whole batch is ready. A cancelled or failed read discards the batch,
so no partial channel update appears. The previous grid stays visible while
reading. Fully cached selections skip the 40 ms settling delay. During
navigation Blender checks for changes every 10 ms, subject to its event loop.
Moving within the same blocks keeps an active read. Changing the selection
discards that dataset’s old result. A shared read continues for other
datasets that still need it. Once the last requester leaves, the worker
stops between Dask batches. A read
already in progress can finish and populate the cache. Blender allows one
second for an active read to acknowledge cancellation, or up to 15 seconds
if the worker has yet to start the batch. After that it stops the worker
and starts a fresh one when needed. No temporary volume files are
written. You can navigate or press Esc to cancel while the worker reads.
A reload keeps the previous data visible until the new data is ready.
Background loads and render-time frame changes still wait for the data. Mesh updates and Geometry Nodes evaluation can still pause the UI.
For large interactive loads, Blender calculates the exact minimum and maximum
of the loaded voxels and samples 65,536 values for the initial histogram.
The worker refines the histogram using all loaded voxels in memory without
rereading the source or resetting edited color ramps.
Contrast stays fixed during navigation, so later brighter samples may clip.

Each channel uses **Import Microscopy Volume** in the volume and surface trees.
Its **Scale Mode** menu switches between **Multiscale** and **Static Scale**.
Each import keeps its own menu setting. Static Scale returns to the scale
chosen at import, or the smallest scale for a Dynamic Data Scale import.
The volume and surface can display different resolutions and crops.
For example, you can keep a surface at a fixed resolution while the
volume adapts to the camera view.
Its **Source** menu defaults to **VDB** for file imports. The loader sets it
to **In RAM** for streaming. Changing the menu alone does not start a stream
or generate a file. In RAM mode, the holder stores three consecutive
float32 intensities per vertex in XYZ order. Each packed range starts at a new
vertex. Imports with matching samples can use the same range until their
views or normalization diverge. The holder
passes **Packed Volume Data** through its Geometry Nodes bundle and displays one point
at the origin so intensities do not affect viewport framing. Keep the
holder modifier enabled and avoid Edit Mode on the holder. Its underlying
vertices are data and change as you navigate.
The stream runs for the current session only. Saving a blend can retain the
current voxel values. After reopening, select **Cache in RAM**, enable **Update data**
and press **Reload** to reconnect to the source.

Selecting a holder in the Reload field fills in its last loaded source,
scale, storage mode and custom cache directory. If the source changes,
Blender reads its metadata again. To replace the source, select the holder
first, then edit the source field and reload with **Update data** enabled.
A settings-only reload preserves the saved import choices.
The RAM controls and default slicing mode remain shared across datasets.

## 3. Check metadata

The metadata populates **automatically** from the file:
![metadata panel](../figures/panel_metadata.png)

This contains:

- Pixel Sizes
  > Dynamic Data Scale uses the finest native array as its coordinate reference. Pixel sizes are editable at that resolution and apply across the pyramid. Voxel index zero refers to the first voxel’s center. Each level keeps its specified translation. Static scales show the selected level’s pixel sizes.
  > This may be truncated in the view, up to 6 decimal places are used.
  > Square pixels share an XY pixel size field. When X and Y differ, each axis has its own editable pixel size. If the file gives the spatial pixel sizes in different units, they are converted to the unit of the first spatial axis.
  > For OME-Zarr, the shift between the resolution levels is applied, so that different levels align. The position of the data itself is not used.
- Pixel Units 
  > Å, nm, µm, mm, or m
- Axis order
  > A piece of text such as 'tzcyx'. number of letters needs to match the number of axes. Allows remapping of axis order by editing the text field.
- Time (only if time axis exists)
  > Start and end frame, allows you to clip the time axis before loading.


## 4. Set channels

Next we see the channel interface:
![alt text](<../figures/tutorials/Screenshot 2025-07-03 at 09.48.21.png>)

From left to right:

- Channel name (editable)
- Visualization types:
    - Volume {{ svg("outliner_data_volume") }}    
    - Surface {{ svg("outliner_data_surface") }}    
    - Labelmask {{ svg("outliner_data_pointcloud") }} 
- Emission on/off {{ svg("light") }}
- Colormap type:
    - Single Color {{ svg("mesh_plane") }}    
    - Linear {{ svg("ipo_linear") }}
    - Diverging {{ svg("lincurve") }} 
    - Categorical {{ svg("outliner_data_pointcloud") }} 
- Color Picker ( if {{ svg("mesh_plane") }} )


The **Visualization type** defines which [objects](./3_objects.md) will be loaded. If **none** are clicked in a channel, this channel will not be loaded. 

When loading with **Emission** on {{ svg("outliner_ob_light") }}, the objects of this channel will by default emit light. If this is off {{ svg("light") }}, they will reflect/scatter light from the scene or background.

The **Colormap** choice gives basic options for color before loading. If 
{{ svg("mesh_plane") }} Single Color is picked, the colormap will be linearly black -> color picked in the color picker. 

Defaults can be changed in the [preferences](./preferences.md).

!!! warning "Labelmasks"
    Labelmasks {{ svg("outliner_data_pointcloud", "small-icon") }} expect an array with separate integer values per object. If it gets a data channel, it will try to still split it into separate objects

## 5. Extra import settings (optional)
These settings are below the **Load** button. Most users can leave them at their defaults for a first load.

![On-load scene and slicing controls](<../figures/on load settings.png>)

The panel is ordered as follows:

1. **On load – Scene**
    - {{ svg("world") }} sets the world color to white when any non-emissive channel is loaded, or black when all loaded channels emit light.
    - {{ svg("scene") }} applies Microscopy Nodes' responsive render defaults. It turns itself off after a successful load so later loads do not overwrite settings you have changed.
2. **On load – Slicing**
    - {{ svg("geometry_nodes") }} **Geometry** adds a **Mask Grid** or **Mask Mesh** node to each loaded data object. This supports arbitrary masks and sparse reloading, but its voxelized boundaries can look stepped.
    - {{ svg("material") }} **Shader** clips the rendered material with the Slice Cube. It gives a clean box boundary but does not mask the underlying data.


## 6. Set coordinate scale and location

The {{ svg("con_sizelike") }} scale and {{ svg("orientation_parent") }} location controls sit below the extra-settings box. They are **responsive controls**, not one-time loading options: changing either one updates an already loaded dataset immediately.

![Coordinate scale and dataset location controls](<../figures/coord spaces.png>)

{{ svg("con_sizelike") }} **Microscopy scale → Blender scale** converts the physical units of the dataset into Blender meters. **Auto** chooses a practical scene size. Manual choices are available for nm, µm, mm, and m, with output scales in meters, decimeters, or centimeters; `nm → cm (Molecular Nodes)` matches Molecular Nodes conventions.

{{ svg("orientation_parent") }} defines the **input location**:

- `XY Center`
- `XYZ Center`
- `Origin`

The location is applied through the dataset's holder, so **XY Center**, **XYZ Center**, and **Origin** reposition the whole hierarchy without changing the data coordinates inside it.

## 7. Load

Press the big `Load` button to load a dataset

Switch the viewport to {{ svg("shading_texture") }} Material Preview or {{ svg("shading_rendered") }} Rendered Preview to see volume data. The resulting hierarchy contains a holder, the selected data objects, an Axes object, and a Slice Cube.

Next, use [Adjust color, contrast, and opacity](./visualization.md) to make the signal readable, or see [How Microscopy Nodes works](./workflow_overview.md) for an overview of the generated scene.

## 8. Reload data or settings

After a load, the {{ svg("file_refresh") }} Reload field points to the dataset
holder. Changing the source path keeps that target. Clear **Reload** before
loading a separate dataset, or choose another holder to update it in place.

![Reload holder with Reload only visible, Update data, and Update settings enabled](<../figures/reload buttons.png>)

- {{ svg("file") }} **Update data** replaces the source, scale, storage, or selected time range.
  Switch between **Dynamic Data Scale** and a fixed scale in **Cache in RAM**.
  Selecting a file cache switches to a fixed scale. Check the scale before
  reloading. The existing volume and surface objects keep their import nodes.
- {{ svg("material") }} **Update settings** reapplies channel representations, colors, emission choices, and other loading settings.

Turn off **Update settings** when replacing a small working scale with final high-resolution data while retaining shader edits. Turn off **Update data** to change the appearance or visibility of existing channels
without generating files or replacing the live reader. Enable **Update data** to
load additional channels or create a new representation.

The reload panel updates the default channels for one file. Independent
inputs added with Python’s `import_grid()` keep their placement, Include
settings and graph connections. Switching from RAM to a file cache exports
these grids along with the default channels. Save anonymous arrays to a
file cache before closing Blender if you need them in another session.

A complete file cache can be reopened without launching a separate Blender
export process. Use **Overwrite files** to regenerate data changed at the
same source path.

**Reload Only Visible** is available when **Update data** is enabled and
the destination is a file cache. It uses the volume’s geometry mask to
restrict the exported data. **Cache in RAM** ignores this option and
continues to follow the current culling settings. RAM storage supports
volumes and surfaces. Choose a file cache for label masks.

For regional high-resolution loading, continue with [Large datasets and sparse reloading](./large_data.md).
