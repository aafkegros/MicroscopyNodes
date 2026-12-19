# Implementing the Python API and shared GUI builders

The [prototype](README.md), [typed contracts](stubs/microscopynodes/) and [examples](examples/) define the public behavior. Deliver the work in seven reviewable changes. Keep the existing GUI operational after every change. The first milestone is a file loaded from Python and the GUI through the same pipeline. The second is a custom graph that survives a GUI reload.

## Shared architecture

```text
GUI panel → parse_blender_ui ───────────────┐
Python factories → DatasetModel ────────────┴→ validated request
                                                 ↓
                                   prepare data and artifacts
                                    ↙                       ↘
                          synchronous script         modal GUI job
                                    ↘                       ↙
                                    apply on Blender main thread
                                                 ↓
                                   default representation recipes
                                                 ↓
Python with ds.volume() as volume ──────→ same graph and shader operations
```

Use the existing Pydantic models as the input contract. The public `min.Dataset` handle wraps the internal `DatasetState` in [blender_state/dataset.py](../../microscopynodes/blender_state/dataset.py). Internal callers currently use `None` to detect absent objects. Public handles always exist, expose `.exists` and resolve the current backing object on demand. Share one state per holder and invalidate stale references on undo, deletion or file load.

| Internal hook | Responsibility | Callers |
| --- | --- | --- |
| `build_request` | Snapshot model, target scene and holder, update flags and explicit scene options. Validate without mutating the scene. | Python load, GUI load and reload |
| `build_channel_request` | Validate a single new or disabled source against the live model and identify which channel needs preparation. | Internal `DatasetState.add_channel` |
| `prepare_data` | Resolve requested source artifacts, allow cached hits, start RAM preparation or file export, support finish and cancel. | Synchronous runner and modal operator |
| `apply_import` | Revalidate target, apply prepared data and settings, attach streams and commit reload metadata. Return the dataset. | Both runners |
| `ensure_representation`, `bind_source` | Reuse or create objects, import nodes and data bindings for a requested source and representation. | Default recipes and edit contexts |
| `publish_channel`, `replace_channel`, `bind_shader` | Manage bundle links, stable output IDs, visibility and shader slots. | Default recipes and edit contexts |

The GUI owns panel state, progress, redraw, error display, cancellation, selection and the reload pointer. Python raises exceptions and returns live handles without changing the panel's input file or active selection. Both paths use the same scene placement, cache, source and graph rules. No script should have to populate scene form fields or call a UI operator.

## Delivery sequence

### 1. Capture current behavior and extract the import pipeline

Implemented internally in [import_pipeline.py](../../microscopynodes/blender_state/import_pipeline.py). The [integration tests](../../tests/test_import_pipeline.py) exercise the boundary.

For a validated dataset model, `run_import(build_request(model))` prepares and applies the import synchronously. A GUI reload passes an explicit holder and update flags. The modal operator calls `prepare_data(request, modal=True)`, polls the returned job until ready and calls `apply_import(job)` once. Always close an abandoned job to release its worker or staged RAM read. Direct callers receive the dataset and retain their Blender selection and panel reload target.

The internal runtime dataset can also accept a single `ChannelModel` with its desired representations enabled.

```python
from microscopynodes.blender_state.import_pipeline import build_request, run_import

dataset = run_import(build_request(model))
added = dataset.add_channel(channel)
```

Both operations go through `prepare_data` and `apply_import`. File workers receive only the requested channel on addition. RAM uses one budget across the complete dataset and reuses packed samples when the frame, visible blocks and level still match. A new source can share a file-local channel index with an existing source. Its dataset slot identifies its import nodes, shader input and RAM cache. The existing model requires unique names and matching physical units.

Keep the live dataset returned by the import. Reconstructing the model from a holder and round-tripping multiple sources through the single-file GUI reload panel belong to phase 3. This internal method imports source data. The proposed geometry editor's `volume.add_channel` will publish an output socket, which can be derived entirely from sources already loaded.

- Add parity fixtures for a small multichannel time series, a surface and a label mesh. Compare evaluated bounds, frame range, grid names, transforms, switches, shader links and import settings. Exclude incidental Blender names and node positions.
- Extract the preparation and application decisions from [UI operators](../../microscopynodes/ui/ops.py) and [dataset state](../../microscopynodes/blender_state/dataset.py). Start with the existing graph builders. Make preparation the single owner of cache checks, stream initialization and export. Applying a completed job must never export or read the first frame twice.
- Route both existing operators through these hooks. Snapshot options before modal work starts. Keep timers, render waits, timeout handling and worker cleanup in the GUI runner. Move selection, reload pointer updates and render option resets out of dataset state.
- Test cancellation, worker failure, a deleted target and changing panel selections mid-load. Keep the previous stream and reload metadata until the replacement succeeds. Settings-only refresh must work offline without touching the cache. Neither update flag set is a no-op.

### 2. Ship the first shared file workflow

Implemented in [file options](../../microscopynodes/file_to_array/options.py) and the [public API](../../microscopynodes/api/). The [file API tests](../../tests/test_file_api.py) cover placement, level selection, cache locations and model edits. The [operator parity test](../../tests/test_import_pipeline.py) compares both operators with `min.load`. Public bundles expose the existing default connections. Graph editing and `visualize=False` follow in phase 4.

- Move file option discovery, default selection, calibration, naming and cache path resolution out of scene-dependent helpers. Pass preferences and overrides explicitly. Let the GUI adapter and `DatasetModel.from_file` consume the same reader results. Preserve existing reader affines unless calibration was explicitly changed.
- Expose `min.open`, `min.load`, native model types and `Scene.current()`. Return a public dataset handle with read access to existing representations. Add editing in step 4. Keep reader and worker imports free of registration side effects. Preserve an explicit scene scale on the first load. Test auto placement, µm to Blender meters, static options, dynamic RAM and all file cache locations.
- Compare GUI, background and Python results on the same fixtures, including nondefault visualization settings. Confirm script loading works with an empty GUI form. This is the first milestone.

### 3. Separate source identity, output identity and persistence

- Add `min.Dataset.from_holder(obj)` to the typed contract and runtime so scripts can attach to GUI-created datasets. Use the same resolver for GUI reload. Validate the holder and reuse its session without importing data again.
- Keep `data.ix` as the index in the original array. Assign a stable dataset-local source ID and a separate output ID and shader slot per representation. Preserve legacy `ch_idN`, socket identifiers and animation paths where available. Resolve by ID even after renames.
- Store versioned source descriptions, managed output bindings and slots on the holder and managed nodes. Retain the existing single-file reload properties for compatibility. Avoid serializing arrays, live sockets or stream state. Reconstruct old bindings from existing import nodes, bundle items, frames and actual shader links. Write upgraded metadata only after a successful update.
- Generalize the GUI reload adapter beyond the first source. Populate existing channel rows by registered source ID. For mixed sources show the source path or session label per row, preserve per-source calibration and resolution, and disable ambiguous global source overrides. Keep derived outputs separate from source rows. Do not silently drop them when the panel rebuilds a model.
- Test two files both using index zero, rename, save/reopen, legacy files and a missing source. Report unavailable inputs and retain their graphs. Require reattachment or persistent export for anonymous data after reopening.

### 4. Implement lazy handles, geometry editing and default recipes

- Implement `min.Dataset()`, `visualize=False`, `add_source`, `edit.dataset` and callable volume, surface and labelmask handles. Defer bounds, scale resolution and streams for empty datasets. Entering an edit creates only the requested representation. Reopening it reuses its object and tree.
- Split [channel construction](../../microscopynodes/blender_objects/base.py) into source binding, optional slicing, grid or mesh processing, bundle publication and material binding. Default volume, surface and labelmask builds invoke those exact operations. Reuse existing node groups, layout and socket names. Keep the actual nodebpy tree active without clearing or rearranging existing nodes.
- For new trees use the import group's existing `Include` input directly, enabled on creation. Stop creating per-channel Boolean modifier inputs. Keep the surface threshold socket independent of the old switch index. Bind GUI source inclusion to the same input and preserve manually linked or animated inputs on reload. Retain existing modifier links and keyframes in legacy trees.
- Keep output visibility independent. Implement `channel.visible` as a branch-local shading control that preserves published geometry for downstream consumers. Hiding one derived output must never disable a shared import. Excluding an import deliberately affects all branches using that instance.
- Expose typed group outputs and implement `read_grid` with Object Info and Get Named Grid in holder space. Reject foreign sockets and dependency cycles. For managed edits, stage new nodes and record prior links and settings for rollback. Direct bpy edits remain caller-owned.
- Give default slicing its own managed connection before custom processing. A settings refresh may update that connection only while it is still owned. Never overwrite an arbitrary link feeding a bundle or grid-to-mesh node. Test custom masking across slice toggles and failed edits.

### 5. Support arrays, independent sources and streaming

- Implement the native array and channel factories, then thin image and label adapters. Share affine validation, XYZ pixel size conversion and axis mapping with the GUI. Preserve Dask chunks and laziness. Use the existing fixed-level and dynamic planners. Default labels to temporary mesh export and reject explicit RAM label imports.
- Resolve options, cache paths and buffer bindings per registered source. Replace the first-file assumption in [RAM streaming](../../microscopynodes/blender_state/in_memory.py). Hold anonymous arrays in the session and perform their reads or exports in process. Keep existing worker paths for reopenable sources. Release session data when its final owner is removed.
- Replace RAM switch scanning with discovery of bound Import Multiscale Grid instances in the holder's representation trees. Match by holder and registered source ID. Ignore removed, unloaded or excluded instances. Share one read and budget allocation across all included instances of a source. Release that allocation when the last one is excluded or deleted. Reconcile after edits, reloads, undo and frame changes.
- Read unlinked `Include` values at the evaluated frame. Resolve legacy group inputs from the evaluated modifier. For arbitrary links whose value cannot be read in Python, keep the source resident and let Geometry Nodes evaluate inclusion. Preserve view and render culling while accounting for other objects reading a hidden volume. No traversal of arbitrary processing branches is needed to decide inclusion.
- Adapt the RAM budget and node-link tests for default unlinked inputs. Retain legacy fixtures. Cover a present but disconnected import (still consumes budget), an excluded import, shared volume/surface use, removal, keyframed inclusion and cross-object reads.
- Recompute union bounds, unit conversion and time range on source addition while preserving existing world placement and user transforms. Test the calibration, multiple-source and masking examples, frame changes, RAM budget pressure, cancellation and RAM-to-file reload.

### 6. Share shader editing and finish GUI reload integration

- Build the GUI's default shader branches through the same live handles used by scripts. Keep a single material per representation. Allocate slots by output ID and grow capacity without losing links. Preserve mesh filtering when coloring from a projected attribute.
- Implement managed style copies, contrast pairs, multi-stop curves, per-channel overrides, alpha controls and scoped nodebpy edits. Bind existing GUI controls to the same setters. Track which fields the GUI actually changed so absent controls cannot flatten a custom ramp or reconnect a replaced shader.
- Exercise GUI data-only, settings-only and combined reload after Python edits and Python edits after GUI import. Verify branch isolation, hidden-source dependencies, projection, keyframes, slot growth, renamed channels and saved graphs. This is the second milestone.

### 7. Release and document

- Run the existing pytest suite and new integration cases with the project's pinned Blender Python environment. Run every prototype example against the installed extension without the design stub path. Exercise modal cancel/retry and undo/redo interactively, plus a background render of the masking and projection scenes.
- Verify package exports in both development and installed extension namespaces. Compare runtime signatures and node sockets with the design checks. Publish typed public modules, example-based API docs and a GUI-to-Python guide. Remove superseded construction paths once parity passes.

## Scope and rollout

Keep the existing panel layout and operator IDs. Add only the source identification and reload safeguards required for mixed datasets. A visual graph editor, napari dependency and new cache format are outside this migration. Keep the original loader compatibility entry points as thin delegates while tests or external callers still use them. A release is ready when the same model yields equivalent Blender data from either entry point and editing through one preserves work done through the other.
