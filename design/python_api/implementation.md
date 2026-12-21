# Implementing the Python API and shared GUI builders

The [prototype](README.md), [typed contracts](stubs/microscopynodes/) and [examples](examples/) define the public behavior. Deliver the work in seven reviewable changes. Keep the existing GUI operational after every change. The first milestone is a file loaded from Python and the GUI through the same pipeline. The second is a custom graph that survives a GUI reload.

## Shared architecture

```text
GUI panel → parse_blender_ui ───┐
Python factories → DatasetModel ┼→ build_request → prepare_data
ds.add_channels(...) ────────────┤                      ↓
Scripted edits → queued nodes ──┘               apply_import
                                                       ↓
                                                Dataset._apply_batch
                                               ↙                      ↘
                                      default recipes           explicit targets
                                               ↘                      ↙
                                                geometry.bind_import
                                                       ↓
                                              attach RAM stream if used
```

The GUI and Python API use the same [Dataset](../../microscopynodes/blender_state/dataset.py) class. It wraps a Blender holder using databpy, finds managed children on demand and exposes `.exists` for each representation. Pydantic models describe import requests. Blender owns the resulting scene.

### Ownership rules for phase 4 and later

**Blender is the source of truth once an import has been applied.** A wrapper is a way to find and edit the actual Blender data. Closing an editor, dropping a Python variable or opening a second handle must leave the scene intact.

| Question | Read from | Lifetime |
| --- | --- | --- |
| What did the caller request? | Pydantic input, including lazy arrays, calibration and defaults | Import job or active editor |
| What exists now? | Holder children, modifiers, node groups, bundle sockets, links, material frames, drivers and keyframes | Blender scene |
| Which parts can Microscopy Nodes manage? | Existing holder properties and minimal identifiers on the managed nodes and sockets | Saved with those Blender data blocks |
| Which data can be read now? | File readers, cache artifacts and the active RAM stream | File or active session |
| What should a GUI action do? | Panel inputs and explicit update flags | One request |
| What gets cleaned up after an edit? | Temporary resources and import jobs. Blender keeps graph and material changes. | One edit context |

Do not serialize the model on the holder, maintain a Python registry of datasets, infer the original palette from a ramp or mirror the graph in Python. A copied style is an explicit user snapshot. User changes in Blender, bpy and nodebpy are equally authoritative. Leave unknown nodes and links alone. If a custom link controls a value that Python cannot evaluate, expose that link and report the limitation.

Keep these three operations distinct.

- `ds.add_channels(models)` imports a batch of sources on any holder. `ds.add_channel(model)` delegates to this operation for one source.
- `volume.import_grid(source)` binds a source in one active tree. Where preparation needs missing input data, require an explicit source. Never reconstruct a dataset model from an attached holder.
- `volume.add_channel(name, grid=...)` adds an existing socket to the bundle, including derived results on attached holders. This needs only Blender resources. The same applies to reading or replacing a bundle entry.

Use the [ten workflow examples](workflows.md) as design checks. Keep domain algorithms and independent graphs in NumPy, external libraries, nodebpy or bpy. Add a Microscopy Nodes hook only where a script needs knowledge of a managed object, transform, sample range, time or binding.

| Internal hook | Responsibility | Callers |
| --- | --- | --- |
| `build_request` | Separate the data batch and display settings, capture the target and update flags. Validate without mutating the scene. | Python load, GUI load and reload |
| `build_channels_request` | Read storage and reserved IDs from the holder and validate the incoming batch. | `Dataset.add_channels` |
| `prepare_data` | Resolve requested source artifacts, allow cached hits, start RAM preparation or file export, support finish and cancel. | Synchronous runner and modal operator |
| `apply_import` | Revalidate target, apply prepared data and settings, attach streams and commit reload metadata. Return the dataset. | Both runners |
| `_EditSession._commit_imports`, `bind_pending_imports` | Submit surviving import nodes in a single request on successful exit. | Scripted graph edits |
| `Dataset._apply_batch` | Place the batch, apply recipes or bind explicit nodes, and finish the stream and timeline update. | Both runners |
| `geometry.bind_import` | Write one prepared grid or label mesh to a specific Blender node and its managed affine. | Default recipes, reloads and scripted imports |
| `add_channel`, `replace_channel` | Edit the actual bundle links and shader branches. Resolve slots from connections. | Default recipes and edit contexts |

The GUI owns panel state, progress, redraw, error display, cancellation, selection and the reload pointer. Python raises exceptions and returns live handles without changing the panel's input file or active selection. Both paths use the same scene placement, cache, source and graph rules. No script should have to populate scene form fields or call a UI operator.

## Source and channel boundary

[Array conversion](../../microscopynodes/file_to_array/arrays.py) splits a NumPy or Dask array into lazy `SourceModel` instances. File readers return a `SourceLevel` for each resolution. The GUI and high-level constructors create `ChannelModel(source=..., viz=...)` recipes. The `DatasetModel.sources` mapping resolves those source objects on demand.

The GUI and convenience loaders choose the default visualizations. `build_request` keeps those settings on the Blender side and translates each recipe into a `SourceImport` requesting a grid, a label mesh, both or neither. Volume and surface share the same grid. A scripted `import_grid` requests only a grid and needs no visualization recipe.

`ImportBatch` groups these requests for one worker message or RAM read. It shares the storage policy and bounds calculation with the public model. Each source’s `products` mapping starts with empty constructors and metadata, then preparation fills the requested entries. The file worker can return those entries without replacing the original lazy arrays. RAM keeps a single buffer per imported source.

`apply_import` passes the batch and display settings separately to `Dataset._apply_batch`. Scripts call `add_channel()` with a grid or mesh. The public method and default recipes share `_add_channel()`, which keeps prepared shader defaults out of the scripting signature. The GUI’s Add Empty Channel operator calls the shared private `_add_channel()` helper directly to create an unlinked bundle input and its shader. Default recipes supply the prepared intensity range, histogram or label count and associate the import with the resulting Blender bundle socket. Scripts choose which sockets to add independently of source binding. The default color follows the new channel’s position in the bundle, including after shader rewiring.

### Channel controls

[Channel inputs](../../microscopynodes/blender_objects/channel_inputs.py) associate a bundle socket identifier with a Blender interface panel identifier on the bundle node. The panel contains the actual interface sockets. The live wrapper resolves values on the modifier by socket identifier. It stores no copies of socket names, values, links or animation. Default surfaces and scripts use the same `expose_input` method. Existing flat threshold and Include inputs remain readable in older scenes.

`sort_channel_inputs()` matches the managed panels to bundle order and names in place. Include controls the underlying import instance. Threshold controls Grid to Mesh. The [targeted checks](../../tests/test_channel_inputs.py) cover scripted and default controls, RAM, animation, ordering and reopening saved files.

### Geometry and shader construction

The [geometry helpers](../../microscopynodes/nodes/geometry/builders.py) create import nodes, apply grid metadata and connect sockets to the channel bundle with `add_bundle_input()`. The default paths use a reroute so switching slice modes can change its incoming link without replacing downstream processing. Surfaces expose the threshold on the returned Grid to Mesh node through the same channel controls as scripts.

The [shader helpers](../../microscopynodes/nodes/shader/builders.py) use the public [volume_shader and mesh_shader functions](../../microscopynodes/nodes/shader/paths.py) to build the same shading paths available to scripts. Each result references nodebpy nodes in Blender. It holds no copy of their values. The public histogram helpers draw a display from bin counts and refresh it in place. Connecting it is a separate step that checks the live Add Shaders inputs for a free slot. The frame records the bundle socket identifier so moving a shader connection does not change the channel it belongs to. [Histogram refreshes](../../microscopynodes/nodes/shader/histogram.py) update the existing curve in place.

The internal helpers work with Blender trees, frames and nodebpy sockets. Default recipes select the paths and settings. The wrapper binds prepared data and connects the resulting channels. The [builder tests](../../tests/test_channel_builders.py) cover slicing, branch connections and histogram updates.

### One multichannel wrapper and default recipes

[MultiChannelObject](../../microscopynodes/blender_objects/multichannel.py) wraps a holder child selected by its existing modifier name. The dataset keeps three lazy default handles. Each resolves the current Blender object on access. The live object type determines whether to accept grid or mesh channels. Python type hints distinguish `MultiChannelObject[VolumeChannel]` from `MultiChannelObject[MeshChannel]`.

All multichannel objects share `min_keys.MULTICHANNEL`. The [live mapping](../../microscopynodes/blender_state/dataset.py) reads the dataset-local name from each child’s modifier, for example `[Microscopy Nodes Annotations]`. The same key may occur under different holders. Duplicate keys under one holder raise an error.

The local names `volume`, `surface` and `labelmask` select the default recipes for loaders and GUI updates. The lazy handles resolve those same names when used in scripts. `ds.mesh("surface")` and `ds.surface()` yield the same wrapper. A modifier rename moves a graph to its new key and leaves the old slot available. A Blender object rename alone has no effect on a modifier key.

Source discovery, slot reservation, placement updates and the mixed-file reload check include all managed objects. Default handles take precedence in source lookup. Named objects participate in data rebinding without running default graph construction or style updates. [Named object tests](../../tests/test_named_objects.py) cover shared RAM grids, reopening, placement and edits across trees.

The GUI, loaders and dataset appends use [default recipes](../../microscopynodes/blender_objects/recipes.py). Each recipe creates an import, adds the slicing control and calls the same private channel builder as the scripting method. The volume recipe supplies the histogram and intensity range. The surface recipe runs Grid to Mesh and exposes its threshold. The label recipe imports meshes and remaps object IDs for coloring. The import’s Include control remains shared by its consumers.

A scripted edit starts with the existing graph or an empty bundle. It can import a grid into any tree and choose the processing before adding an output. A mesh added by a script has no implicit threshold or object-ID mapping. On reload, a scripted grid import with a matching prepared grid reuses that data while keeping its Include setting and downstream graph. The recipes read the import’s Blender bundle binding to identify their own paths. No recipe or source configuration is saved on the wrapper.

Use the default node names and existing socket bindings for GUI updates. A custom tree that removes those conventions can fall outside GUI support. Avoid adding a recipe registry or rebuilding a custom tree on reload. Masked file reload already evaluates the default volume bundle in the [GUI operation](../../microscopynodes/ui/gui_to_data_model.py) and restores the original output link.

## Delivery sequence

### 1. Capture current behavior and extract the import pipeline

Implemented internally in [import_pipeline.py](../../microscopynodes/blender_state/import_pipeline.py). The [integration tests](../../tests/test_import_pipeline.py) exercise the boundary.

For a validated dataset model, `run_import(build_request(model))` prepares and applies the import synchronously. A GUI reload passes an explicit holder and update flags. The modal operator calls `prepare_data(request, modal=True)`, polls the returned job until ready and calls `apply_import(job)` once. Always close an abandoned job to release its worker or staged RAM read. Direct callers receive the dataset and retain their Blender selection and panel reload target.

A single append accepts a `SourceModel` with optional visualization settings or a complete `ChannelModel`.

```python
from microscopynodes.blender_state.import_pipeline import build_request, run_import

dataset = run_import(build_request(model))
added = dataset.add_channel(source, viz=micn.ChannelVizModel(surface=True))
```

Both operations go through `prepare_data` and `apply_import`. File workers receive only the requested channel on addition. RAM uses one budget across the complete dataset and reuses packed samples when the frame, visible blocks and level still match. A new source can share a file-local channel index with an existing source. Its dataset slot identifies its import nodes and RAM cache. Read the actual shader input from the material links. The model disambiguates names with `_001`, `_002` and subsequent suffixes and requires matching physical units.

Initial imports and appends share the same batch binding operation. An explicit reload can also disable omitted imports. Appends only initialize incoming branches.

- Add parity fixtures for a small multichannel time series, a surface and a label mesh. Compare evaluated bounds, frame range, grid names, transforms, switches, shader links and import settings. Exclude incidental Blender names and node positions.
- Extract the preparation and application decisions from [UI operators](../../microscopynodes/ui/ops.py) and [dataset state](../../microscopynodes/blender_state/dataset.py). Start with the existing graph builders. Make preparation the single owner of cache checks, stream initialization and export. Applying a completed job must never export or read the first frame twice.
- Route both existing operators through these hooks. Snapshot options before modal work starts. Keep timers, render waits, timeout handling and worker cleanup in the GUI runner. Move selection, reload pointer updates and render option resets out of dataset state.
- Test cancellation, worker failure, a deleted target and changing panel selections mid-load. Keep the previous stream and reload metadata until the replacement succeeds. Settings-only refresh must work offline without touching the cache. Neither update flag set is a no-op.

### 2. Ship the first shared file workflow

Implemented in [file options](../../microscopynodes/file_to_array/options.py) and the [public API](../../microscopynodes/api/). The [file API tests](../../tests/test_file_api.py) cover placement, level selection, cache locations and model edits. The [operator parity test](../../tests/test_import_pipeline.py) compares both operators with `micn.load`. Public bundles expose the existing default connections. Phase 4 adds editing on an empty `Dataset()` or a loaded holder.

- Move file option discovery, default selection, calibration, naming and cache path resolution out of scene-dependent helpers. Pass preferences and overrides explicitly. Let the GUI adapter and `DatasetModel.from_file` consume the same reader results. Preserve existing reader affines unless calibration was explicitly changed.
- Expose `micn.open`, `micn.load`, native model types and `Scene.current()`. Return a public dataset handle with read access to existing representations. Add editing in step 4. Keep reader and worker imports free of registration side effects. Preserve an explicit scene scale on the first load. Test auto placement, µm to Blender meters, static options, dynamic RAM and all file cache locations.
- Compare GUI, background and Python results on the same fixtures, including nondefault visualization settings. Confirm script loading works with an empty GUI form. This is the first milestone.

### 3. Wrap Blender objects and distinguish sources from outputs

See the [channel wrappers](../../microscopynodes/blender_objects/channels.py) and [targeted tests](../../tests/test_dataset_state.py).

- `micn.Dataset.from_holder(obj)` validates the holder and wraps its objects without opening files, rebuilding a model or starting streams. Attach again after reopening a scene.
- `ds.sources` resolves managed import nodes by source ID and label on every handle. Only the active edit session holds inputs awaiting preparation. The dataset keeps no source models. A successful edit binds the surviving nodes in one batch, visible to every handle.
- `source.ix` indexes the original array. A dataset-local source ID distinguishes two files that both supply channel zero. Managed import nodes store that ID and a bundle socket identifier. Shader frames carry the source ID. Older graphs can use their existing node names and bundle mappings.
- Resolve output names and upstream sockets through the bundle. Read visibility from the Include input or its modifier switch and shader slots from links into Add Shaders. For script-created channels, follow direct links and reroutes to a managed import. Leave source association unset through processing nodes. Pass shader configurations explicitly using `ChannelVizModel.volume_shader` or `ChannelVizModel.mesh_shader`.
- Keep the existing holder properties for file reload, cache, scale, placement and streaming. The single-file GUI rejects mixed-file reloads. Data-only updates preserve styling. Update Settings reapplies panel values to managed controls.

### 4. Live geometry editing and default recipes

The [node rewrite subplan](node_rewrite.md) covers the geometry groups used here and the shader groups used in phase 6. Its four changes can be reviewed separately from the dataset API.

Implemented for files in [Dataset](../../microscopynodes/blender_state/dataset.py), [scoped editing](../../microscopynodes/blender_objects/editing.py) and the [geometry builders](../../microscopynodes/nodes/geometry/builders.py). See the [integration tests](../../tests/test_geometry_api.py) and [file example](examples/file_graph.py).

- Empty datasets create a holder and placeholder helpers. Registration resolves placement. Import data is prepared on successful edit exit. Default recipes and scripts use the same import creation, binding, bundle and material builders.
- Each dataset retains one Python wrapper for each of volume, surface and labelmask. It looks up the current Blender child on access. The context yields that same wrapper and keeps pending imports in a private session. It activates the live nodebpy tree without layout or clearing. Edits take effect immediately. Exceptions leave graph and material edits in Blender. The editor restores selection and closes import jobs. Calling `import_grid` again can finish an unloaded node.
- A managed reroute separates the default slicing connection from downstream custom processing. A derived output is identified by its representation and bundle socket. Shader slots follow the actual material links. `visible` controls one shader link and `included` reports a source control when available.
- New imports use Include directly. RAM discovers current instances on refresh and consults a legacy modifier control only if the instance is actually linked to it. Keep custom computed links resident. Preserve keyed and driven values on settings reload.
- Named grid retrieval uses Object Info in relative space and Get Named Grid. Reject foreign sockets and cycles between managed trees. Verify graph identity through a second attachment and save/reopen. Keep interactive undo/redo in the release checks.

### 5. Support arrays, independent sources and streaming

Implemented in [image adapters](../../microscopynodes/api/adapters.py), [model factories and calibration](../../microscopynodes/data_model.py), [API entry points](../../microscopynodes/api/api.py) and the existing import and streaming pipeline. The [array API tests](../../tests/test_array_api.py) exercise live bindings, storage changes, holder-backed source addition, cancellation and five runnable examples. Session-only arrays stay available while the holder streams them or the caller retains a model. Excluding a source frees its sample budget. Re-enabling it reads from the same lazy array.

- `micn.Source` dispatches to `SourceModel.from_file` or `SourceModel.from_array`. Inline NumPy and Dask sources support local RAM reads and synchronous file export. Extend the public dataset array constructor and add the image and label adapters. Share affine validation, XYZ pixel size conversion and axis mapping with the GUI. Preserve Dask chunks and laziness. Use the existing fixed-level and dynamic planners. Default labels to temporary mesh export and reject explicit RAM label imports.
- Preserve per-source reader discovery in [RAM streaming](../../microscopynodes/blender_state/in_memory.py). Resolve runtime buffer bindings from managed import instances. Hold anonymous arrays in the session and perform their reads or exports in process. Keep existing worker paths for reopenable sources. Release session data when its final owner is removed.
- Extend live RAM import discovery to anonymous array sources. Match by holder and managed source ID. Ignore removed, unloaded or excluded instances. Share one read and budget allocation across all included instances of a source. Release that allocation when the last one is excluded or deleted. Reconcile after edits, reloads, undo and frame changes.
- Read unlinked `Include` values at the evaluated frame. Resolve legacy group inputs from the evaluated modifier. For arbitrary links whose value cannot be read in Python, keep the source resident and let Geometry Nodes evaluate inclusion. Preserve view and render culling while accounting for other objects reading a hidden volume. No traversal of arbitrary processing branches is needed to decide inclusion.
- Extend the RAM budget and node-link tests to arrays. Retain legacy fixtures. Cover a present but disconnected import (still consumes budget), an excluded import, shared volume/surface use, removal, keyframed inclusion and cross-object reads.
- Test union bounds, units, timing and preservation of world placement on model-backed imports. Exercise appends on a second handle attached to the holder. Test the calibration, multiple-source and masking examples, frame changes, RAM budget pressure, cancellation and RAM-to-file reload.

### 6. Share shader editing and finish GUI reload integration

Implemented in [live branches](../../microscopynodes/blender_objects/styles.py), [scoped edits](../../microscopynodes/blender_objects/shader_edit.py) and the [shader builders](../../microscopynodes/nodes/shader/builders.py). The [shader tests](../../tests/test_shader_api.py) cover GUI reloads, material edits, saved graphs and static display samples. The [intensity workflows](workflows.md) describe the limits of quantitative interpretation.

Use the [shared shader group classes](node_rewrite.md#3-convert-the-shader-groups) for individual nodes. Channel handles remain responsible for finding and editing branches in a shared material.

- Build the GUI's default shader branches through the same live handles used by scripts. Keep a single material per representation. Associate a managed frame with its output socket. Follow the actual Add Shaders connection and allocate a free input only for new branches. Preserve mesh filtering when coloring from a projected attribute.
- Implement managed style copies, contrast pairs, multi-stop curves, per-channel overrides, alpha controls and scoped nodebpy edits. Bind existing GUI controls to the same setters. Data-only updates leave styling alone. Update Settings explicitly reapplies managed panel values even when unchanged. Preserve custom links and controls outside that request. No previous-settings comparison is needed.
- Exercise GUI data-only, settings-only and combined reload after Python edits and Python edits after GUI import. Verify branch isolation, hidden-source dependencies, projection, keyframes, slot growth, renamed channels and saved graphs. This is the second milestone.

- Use the signed, EM and RGB cases to settle how import ranges, sampling, color and opacity relate. Check zero, black, white and a known intermediate value across file and RAM paths before promising quantitative values. Keep presets opt-in.

### 7. Release and document

The local development package includes inline types and the [GUI and Python guide](../../docs/python_api.md). Each [complete example](examples/) runs as a standalone Blender text block. The [installed extension check](check_installed.py) and [example tests](../../tests/test_api_examples.py) verify the local build. Publication and the full test suite are separate release steps.

- Run the existing pytest suite and new integration cases with the project's pinned Blender Python environment. Run every prototype example against the installed extension without the design stub path. Exercise modal cancel/retry and undo/redo interactively, plus a background render of the masking and projection scenes.
- Verify package exports in both development and installed extension namespaces. Compare runtime signatures and node sockets with the design checks. Publish typed public modules, example-based API docs and a GUI-to-Python guide. Remove superseded construction paths once parity passes.

## Appending to an existing holder

`Dataset.from_holder(holder).add_channels(...)` reads existing bindings, storage and placement from Blender. File-backed appends can proceed with offline older sources. RAM appends require the active stream to preserve its packed samples and timing. A prepared channel only lives in the job and, for RAM, in the reader while it is active. The returned `ImportedSource` reads its current label, path and channel index directly from Blender.

## Next steps after the initial implementation

Steps A and B are implemented for Python. The GUI node and subsequent sections describe proposals and measurements.

### A. Share the binding operation

The [editor](../../microscopynodes/blender_objects/editing.py) creates nodes immediately so a script can wire their outputs. On successful exit it submits only surviving queued nodes to [the import pipeline](../../microscopynodes/blender_state/import_pipeline.py). Reuse of an existing binding skips the import job. Edits without pending data still refresh live RAM inclusion.

All entry points use the same slot allocation rule. Appends and edits check the holder's units and read its storage settings from Blender. Explicit nodes stay on the main-thread request, separate from the serializable data batch. The RAM reader checks their Include controls during staging. Before application, the pipeline verifies the holder, node membership and source IDs. A copied node with the same name or ID cannot take over a queued binding.

[Dataset._apply_batch](../../microscopynodes/blender_state/dataset.py) handles placement, packed data, stream attachment and timeline changes once per batch. Only the default path runs visualization recipes. Both paths use [geometry.bind_import](../../microscopynodes/nodes/geometry/builders.py) to write the prepared product to the actual node and its connected managed matrix. A settings-only request skips data reads. Closing a failed or cancelled job releases staged resources.

[Editor tests](../../tests/test_geometry_api.py) cover exact node targeting, reuse and interrupted jobs. [Array tests](../../tests/test_array_api.py) compare bounds and timing for default and scripted appends. [Holder tests](../../tests/test_dataset_state.py) cover offline file-backed siblings. [Pipeline tests](../../tests/test_import_pipeline.py) cover GUI parity, shared products and modal cleanup.

### B. Update a single import node

The [node update functions](../../microscopynodes/blender_state/node_updates.py) accept a live Blender node or the typed import returned by nodebpy. Both microscopy import groups expose the same operations as methods. These operations apply to a bound node, including an import with no bundle entry. A channel resolves `channel.import_node` to a typed nodebpy wrapper when the binding is unambiguous. Use `.node` for the existing Blender node. No wrapper or source snapshot is persisted. Scripts can pass a selected node directly for derived graphs.

- `micn.update_source(node, model)` prepares the requested grid or label mesh through A. Replacing a shared use allocates a separate source ID and leaves sibling imports intact. Replacing the sole use keeps its slot. Only the chosen node switches binding. All downstream outputs see the change.
- `micn.update_source(node, ds.sources[name])` joins an existing compatible binding on that holder, including its calibration. If this removes the final use of a RAM source, drop the old reader channel and repack retained samples.
- **Calibration belongs to the source.** `micn.update_affine(node, affine)` takes an absolute XYZ transform in dataset units. Resolve all uses by source ID and validate each matrix before writing. Convert through the existing holder origin, keeping its bounds fixed. Refresh RAM visibility using the shared transform. To calibrate one use independently, first give it a separate source.
- The [targeted checks](../../tests/test_node_updates.py) cover shared calibration, splitting and rejoining, labels, animated values, failed preparation, culling, independently calibrated copies of one file and saved graphs with offline data.

#### Future GUI import node (outside this refactor)

Expose most user-facing `SourceModel` settings on an import node, including source location, channel, resolution and spatial calibration where applicable. Read the editable values from Blender and validate them as a source request when applied. Keep the existing binding active while the user edits. Avoid a persistent Python copy of the model.

Both right-click actions should call the same node-targeted `update_source` path as scripts.

- **Apply Changed Settings** validates the edited fields and rebinds the selected node. Use the affine-only path when appropriate.
- **Restart RAM Reader** requests a fresh read of the applied binding even if the source settings are unchanged. Keep pending edits separate. If the reader serves the whole holder, preserve the other bindings, Include controls and current frame when restarting it. Report when the original data cannot be reopened.

Test a shared volume/surface source, a selected node inside a derived graph, a reader restart without settings changes and a failed apply that leaves the previous binding usable. Verify the same behavior from Python and the node menu without a full dataset reload.

### C. Invalidate stale channel handles

The default `ds.volume` handle selects a path. A channel obtained through it should refer to a particular bundle socket on a particular object. The following reproduces a silent change of target with a single-channel file.

```python
model = micn.DatasetModel.from_file(path)
ds = micn.load(model)
name = next(iter(ds.volume.bundle))
saved = ds.volume.bundle[name]
saved.shader.opacity = 0.29
ds.volume.gn_mod.name = "[Microscopy Nodes Archive]"
model.channels[0].viz.opacity = 0.8
ds.update(model)  # creates a new volume
saved.shader.opacity = 0.45
```

Observed in Blender 5.2.0 LTS. Reading `saved.name` while the path is missing raises `RuntimeError`. After recreation both bundles have an `Item_0` socket. The last line changes the new volume to 0.45 and leaves Archive at 0.29.

Keep lazy default selectors under the proposed contract. On access, verify that the original modifier key still resolves to the same Blender object and bundle socket. Raise `ReferenceError` on a missing or replaced target, including through shader and input handles. Store only the identity needed for this check, with no rename tracking. Reacquire via `ds.objects["Archive"].bundle[name]` or `ds.volume.bundle[name]`. Renaming the Blender object in the Outliner and replacing geometry on the same socket should remain safe. Test the missing path and the reused path separately and verify that neither graph is modified by a stale write.

### D. Measure live lookups before optimizing

Local baseline at `b574ed5` with Blender 5.2.0 LTS via bpy. Each source supplies both volume and surface in one holder. Measurements are median milliseconds per operation over five warmed batches, with 20 calls per batch for single lookups and key listing, one for full traversals. Graph creation, rendering and data preparation are excluded. Reading `path` only reads socket metadata.

| Operation | 3 sources | 30 sources | 100 sources |
| --- | ---: | ---: | ---: |
| `ds.objects["volume"]` | 0.007 | 0.008 | 0.007 |
| `ds.volume.bundle[name]` | 0.041 | 0.057 | 0.103 |
| `ds.sources[name]` | 0.072 | 0.185 | 0.470 |
| `ds.sources[name].import_nodes` | 0.156 | 0.347 | 0.803 |
| `list(ds.sources)` | 0.152 | 0.363 | 0.915 |
| `list(ds.sources.values())` | 0.359 | 6.017 | 46.742 |
| `[s.path for s in ds.sources.values()]` | 0.493 | 10.160 | 79.972 |

To reproduce, start each size in an empty scene with RAM viewport culling disabled. Change the timed expression and batch size to match the table.

```python
import statistics
import timeit
import numpy as np

n = 30
names = [f"Signal{i}" for i in range(n)]
data = np.arange(n * 512, dtype=np.uint16).reshape(n, 8, 8, 8)
model = micn.DatasetModel.from_array(data, axes_order="czyx", channel_names=names)
for ch in model.channels:
    ch.viz.volume = ch.viz.surface = True
ds = micn.load(model)
name = names[-1]
assert len(ds.sources[name].import_nodes) == 2
measure = lambda: [s.path for s in ds.sources.values()]
batch = 1
measure()
print(1000 * statistics.median(timeit.repeat(measure, number=batch, repeat=5)) / batch)
```

The [source mapping](../../microscopynodes/blender_state/sources.py) rebuilds entries for each lookup during `values()`. Each path then searches the import nodes again. If a batch operation needs all bindings, group nodes by ID once during that operation and reuse that traversal for labels and metadata. Keep subsequent calls live. Compare against this baseline and check renames, deleted nodes and Include changes between calls before considering further work.

### E. Keep custom graph recovery limited

Lower priority as workflows move toward focused changes. Document the managed nodes and sockets needed for each operation. Preserve user links, material edits and layout. If a custom graph no longer exposes the required structure, skip unsupported GUI work and give scripts a specific error. Avoid general graph repair or reconstructing a model for a full reload.

### Possible future RAM request queue (design only)

Today the [stream](../../microscopynodes/blender_state/in_memory.py) plans one view per source slot. The [reader pool](../../microscopynodes/io/reader_process.py) schedules streams, and the [worker](../../microscopynodes/io/reader_worker.py) batches misses within a stream. Each registration has its own source graphs and per-slot caches.

A future loader could gather requests from all active holders before dispatch. Group compatible reads by backing array identity and version, internal path, axis interpretation, native level, frame and physical chunk coordinates. Include channel selection and stride when caching processed blocks. Avoid treating equal filenames or equal Blender source IDs alone as equivalent data. For anonymous inputs require a known shared array identity.

Deduplicate in-flight chunks and cache hits, then deliver results only to consumers whose view and binding are still current. Cancelling one consumer should leave work needed by another intact. Keep calibration, normalization, visible regions and packed offsets local to each binding. Charge shared chunks once while budgeting each dense result separately. Measure physical reads and peak memory for overlapping crops, distinct channels in one chunk and rapid changes of frame before changing the reader.

### Future workflows outside the initial refactor

- **Scientific data access is the highest priority here.** Explore `source.read(...)` or `source.to_model()` on an imported source. Distinguish original calibrated data, a selected resolution, a cropped RAM sample and a processed Blender grid. Specify time, region, units, lazy access and errors for missing files or lost anonymous arrays. Never silently substitute rendered or normalized samples for original measurements.
- **Dataset discovery.** Explore `Dataset.from_active()` and a scene-backed `micn.datasets` view. Define selection of a holder versus a child, scene filtering and ambiguous names before adding shortcuts.
- **Evaluated geometry and measurements.** Prototype mean projected intensity per object with a surface channel, evaluated mesh attributes and stable object IDs. Use bpy, databpy, nodebpy and NumPy where possible. Add a microscopy-specific helper only for semantics those libraries cannot supply.

## Scope and rollout

Keep the existing panel layout and operator IDs. Add only the source identification and reload safeguards required for mixed datasets. A visual graph editor, napari dependency and new cache format are outside this migration. Keep the original loader compatibility entry points as thin delegates while tests or external callers still use them. A release is ready when the same model yields equivalent Blender data from either entry point and editing through one preserves work done through the other.
