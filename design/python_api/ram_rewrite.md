# RAM streaming from individual import nodes

**Implementation plan.** Steps 1–6 are complete. The `import_grid()` changes from step 7 are also complete. Step 7 covers the remaining API and GUI changes. This follows the [Python API implementation](implementation.md) and [node rewrite](node_rewrite.md).

## Decision

An import node is one consumer of data. Blender owns the configuration of that instance. The reader decides which work it can share, even when two nodes were created independently. A user should never need to locate another tree or pass its import node to save RAM.

**Each import node owns its affine.** Both grid and label mesh imports store their calibration in Blender on the individual group instance. Two nodes can start from the same model, read the same chunks and have different transforms. Every output connected to one instance follows its transform. Keep the holder mesh, file cache format and GUI workflow. Evolve the group interface with a migration path for saved trees.

## Target scripting API

The following examples describe the intended behavior after the API cutover.

```python
from nodebpy import geometry as g

ds = micn.Dataset("Cells")

with ds.volume() as volume:
    raw = volume.import_grid(path, channel=0, name="DNA")
    volume.add_channel("Signal", grid=raw.o.grid)

with ds.surface() as surface:
    raw = surface.import_grid(path, channel=0, name="DNA")
    surface.add_channel("Outline", mesh=g.GridToMesh(grid=raw.o.grid, threshold=.4).o.mesh)

# Each lookup returns the typed import in that particular tree.
outline = ds.surface.sources["DNA"]
outline.update_source(micn.SourceModel.from_file(other_path, name="DNA"))

# Register just the surface. Translation is in physical dataset units.
affine = outline.affine
affine[0, 3] += 2.0
outline.update_affine(affine)
```

Passing the same `SourceModel` twice should eventually give the same result and read count as passing the path twice. Reusing the Python object has no special meaning. Where a mesh should follow the **processed output** of a different tree, keep the explicit graph dependency.

```python
with ds.mesh("Measurements") as mesh:
    signal = mesh.read_grid(ds.volume.bundle["Signal"])
    mesh.add_channel("Boundary", mesh=g.GridToMesh(grid=signal, threshold=.5).o.mesh)
```

| Public operation | Intended contract |
| --- | --- |
| `model.sources[name]` | Pre-import view of a `SourceModel`. It describes what to read. |
| `obj.import_grid(path_or_array_or_model, ...)` | Create one import instance per call. Reuse its returned grid socket for fan-out. Repeated labels receive local suffixes. |
| `obj.sources[name]` | Resolve a typed import in this tree, including a pending import or one with no output channel. Resolve duplicate labels without mutating Blender. |
| `channel.import_node` | Resolve the one associated node when possible. A derived output can return `None`. |
| `node.affine` | Read a detached 4×4 NumPy array in absolute XYZ dataset units from the current Blender instance. Editing the array has no effect until applied. |
| `node.update_affine(matrix)` | Validate and update only this instance. Keep the same behavior for `micn.update_affine(target, matrix)` with a raw or typed target. |
| `node.update_source(model)` | Stage the replacement data and its model affine together. On success, change only this instance. Preserve downstream links, Include and display controls. Return the same wrapper. |
| `ds.add_channel(...)`, `ds.add_channels(...)` | Retain current convenience returns for the first enabled recipe per input. Select any other instance through its object. |

The editor now accepts a path, array or model. Remove the remaining overload accepting another import node as input to `update_source`, including the top-level function, in step 7. Keep raw bpy and typed wrappers as **targets**. Use `surface.import_grid(path, name="DNA")` for a new input. Reconstructing arbitrary original arrays from a saved graph is outside this work.

Retire the redundant runtime `channel.source` accessor once its bound-only checks are migrated. Preserve `ChannelModel.source`. Where callers need to know about pending data, use the existing internal binding check and document when a node can be updated. Keep dataset-wide enumeration private. Do not introduce a public request API or a persistent source registry.

## Where the current implementation couples nodes

- [Editing](../../microscopynodes/blender_objects/editing.py) creates a slot per scripted import, except when retrying a failed binding. [Node updates](../../microscopynodes/blender_state/node_updates.py) split and rejoin slots.
- [StreamingDataset](../../microscopynodes/blender_state/in_memory.py) groups instances into a `ChannelStream`. Each instance contributes a separate request. The planner reads each Scale Mode independently. Requests with the same view and normalization history can share a delivery. An unresolved transform requires a full view only for that instance.
- [Scene refresh](../../microscopynodes/blender_state/streams.py) divides the limit by active holder, then distinct visible views within each holder. [ReaderPool](../../microscopynodes/io/reader_process.py) queues the planned holders together. [The worker](../../microscopynodes/io/reader_worker.py) shares a bounded cache of decoded blocks across compatible requests.
- [Multiscale reads](../../microscopynodes/io/multiscale.py) already plan visible blocks and interleave Dask misses. [Holder packing](../../microscopynodes/blender_objects/holder.py) packs three floats per vertex and preserves unchanged ranges during partial updates. Keep these primitives.
- [Geometry builders](../../microscopynodes/nodes/geometry/builders.py) now store calibration per instance. [Origin shifts](../../microscopynodes/blender_state/dataset.py) compensate each transform. `update_affine` edits only the selected instance.

## One refresh, end to end

```text
Blender main thread   collect live node settings across holders
                      → budget and plan views → submit requests
Reader                resolve compatible blocks → read each miss once
                      → assemble dense results → deliver to waiting consumers
Blender main thread   validate current requests → normalize → pack per holder
                      → write offsets, shapes, origins and steps to the right nodes
```

Use small, transient records at these boundaries. Extend existing plans and reader messages wherever possible. Never send bpy objects, wrappers or anonymous arrays to the worker.

| Identity | What it distinguishes | Lifetime |
| --- | --- | --- |
| Consumer | One live holder, tree and import instance plus a binding generation | Until deletion, replacement, undo or rebind. A copied node gets its own consumer even when Blender copies custom properties. |
| Requested view | Consumer generation, resolved frame, selected level, stride, bounds and visible block set | Until the desired result changes. A pan within the same blocks can keep pending work. |
| Physical read | Backing array and revision, internal path, native level and physical chunk coordinates on all stored axes, with compatible decoding | Until eviction or source invalidation. One chunk may span channels or frames. |
| Dense result | Ordered sampling and assembly of a particular frame, channel, axis interpretation, stride, region, block coverage and dtype | Through delivery. Within a holder, share a packed range only when the final normalized bytes and layout are equivalent. |

Use the live instance and a runtime generation to route results. Node names and copied IDs cannot establish identity. Keep a strong reference to an anonymous array only while needed. Share local work only for known common backing data and compatible transformations. Separate array objects with equal shapes or contents do not establish that relationship. For files, include a trustworthy version or fingerprint. If freshness is uncertain, limit reuse to a known opening or read batch and invalidate on explicit reload.

## Implementation sequence

Each step should be independently reviewable. Keep the existing execution path working until the replacement passes the relevant checks.

### 1. Establish reference measurements

Instrument test readers at the backing chunk fetch, dense assembly and holder pack boundaries. Count physical reads, bytes, cache hits, peak managed memory, packed vertices and stale deliveries. Record cold and warm runs with identical views, partial overlap, two channels in one stored chunk and two holders. Compare sampled values, origins, shapes and selected levels against independent uncached reads. Counting worker jobs alone misses duplicate I/O.

**Complete.** The [baseline results and reproduction steps](ram_baseline.md) record the current reader’s behavior. Two identical views in one batch fetched two chunks. Two holders fetched those same two chunks twice each. The fixture also distinguishes one packed range feeding two nodes from separate dense results and validates a superseded request.

### 2. Put the affine on each import instance

**Complete.** Blender 5.2 exposes no writable or keyframeable matrix socket default. The [affine helpers](../../microscopynodes/nodes/geometry/affine.py) build a collapsed panel with 12 float inputs on each import. The optional matrix link remains available. The [Blender tests](../../tests/test_import_affine.py) cover precision, saved graphs, animation, undo, legacy migration and origin compensation. Step 6 enabled node-local writes.

Change [Import Microscopy Volume](../../microscopynodes/nodes/geometry/utilities/import_microscopy_volume.py) and [Import Microscopy Meshes](../../microscopynodes/nodes/geometry/utilities/import_microscopy_meshes.py) together. Use a shared group definition with per-instance values. Stop creating an external Combine Matrix node for new managed imports.

1. Prototype storage in Blender first. Prefer a single matrix input if its instance default supports reliable readback, saving and animation in the supported Blender versions. Otherwise expose the 12 coefficients of the first three rows as float inputs in a collapsed Affine panel. Assemble the matrix inside the group with the last row fixed to `[0, 0, 0, 1]`. Test shear, reflection and nonuniform scale. A translation, rotation and scale decomposition would lose shear.
2. Centralize validation, reading, writing and origin conversion in the geometry helpers. Keep holder-relative values in Blender for precision. Subtract the holder’s physical minimum from the absolute translation on write and add it back on read. Convert once. When appending data changes the holder origin, compensate existing instances so their world positions stay fixed. Preserve the existing RAM sampling transform order, `holder_relative_affine @ grid_local_transform`. VDB and label geometry use the holder-relative affine directly.
3. Initialize each default recipe and scripted instance from its own model. Retain the same typed accessor for both groups. Read live Blender values on demand. Stage uncommitted imports from the model until the instance is ready. Keep shader-only settings updates from resetting calibration.
4. Support existing external matrices through a legacy read path. Opening or inspecting a scene must leave its graph untouched. On explicit upgrade or data reload, migrate only recognized static managed inputs after verifying the new values round-trip. Copy a shared static matrix to each instance separately. Preserve unrelated links, socket identifiers where possible, drivers and keyframes. Remove an obsolete managed helper only when unused. Leave animated, driven or custom-linked transforms connected. Report a precise error before any write that would overwrite such a transform, including during origin shifts.

Land the storage and read path first. Keep independent writes gated until step 6 can deliver different views safely. This lets the request collector use the final transform interface from the start.

**Exit check** A new managed import has no external matrix helper. Two instances of one group keep distinct values across duplication, save, reopen and undo. New and legacy graphs match in world space, including after an origin shift. Reading a saved file-backed transform works offline.

### 3. Collect one request per node

**Complete.** [The collector](../../microscopynodes/blender_state/ram_requests.py) rebuilds the requests from the live Blender trees on every refresh. Each request belongs to one channel of the current reader registration. It carries the original node for delivery, a resolved frame, Scale Mode, holder-relative affine, clip volume and visibility. A pending default recipe has a role in place of its node until attachment. Scripted imports use the exact queued node and the incoming model calibration. The [request tests](../../tests/test_ram_requests.py) cover both paths, duplicated inputs, animated placement and fallback under the RAM limit.

Collection leaves the graph untouched. A disconnected import with Include enabled still requests data. Multiple links from one import make a single request.

Split discovery from planning in `sync_imports` and `prepare_view`. Keep Blender reads on the main thread. Resolve holder timing, evaluated Include, object dependencies, Scale Mode, visibility, camera or viewport, slice cube and the evaluated affine of each instance. Use the same transform for geometry and frustum planning. If a custom matrix link cannot be resolved on the CPU, use the uncropped view within budget and report any budget failure. Never borrow another node’s transform. Keep computed Include conservative. A node used by two outputs makes one request. Two imported instances make two requests.

Use the same collector for interactive updates, background loads, rendering and pending imports. Before a node exists, stage a request per intended recipe from the import job and bind it to the actual created instance on commit. Preserve exact pending-node targeting during scripted edits. Initially adapt requests to the old reader and compare plans before enabling divergent sibling views.

**Exit check** Duplicating, renaming or disconnecting a node has the expected effect without modifying the tree during collection. No visible 3D viewport means full-extent planning within budget, with culling restored when a viewport returns.

### 4. Plan views and memory across holders

**Complete.** [Scene refresh](../../microscopynodes/blender_state/streams.py) evaluates one camera or viewport projection, collects all holders and plans their views before dispatch. Slice cubes remain holder-specific. Within each source slot, equal frame, Scale Mode and voxel-space clip matrices have one [view plan](../../microscopynodes/blender_state/in_memory.py). Each distinct visible group gets a share of the holder budget. Separate slots still reserve separate allocations for independent dense assembly. Compatible packed ranges can be shared after normalization.

[Level selection](../../microscopynodes/io/multiscale.py) checks the selected extent, aligned XYZ storage, previous holder positions, partial repacking, dense output, transfer and bounded decode batch. Cache limits are trimmed before the next batch. A staging job replaces its holder in the budget while the previous mesh remains charged. The shared reader permits one transfer at a time. These limits cover managed sample buffers, excluding Blender and third-party allocator overhead.

Each group retains its own plan or error. Neither menu is rewritten. A failed static selection reports a RAM limit error. [Planning tests](../../tests/test_ram_planning.py) cover shared projection, grouping, independent levels, differing crops and replacement pressure.

Gather all visible demand before dispatch. Preserve the current fair share per active holder. Within a holder, group identical demand before dividing its share so a default volume and surface do not halve one another’s resolution. Split incompatible demands and run `plan_view` or `plan_dynamic` independently. Recheck actual allocation sizes after level selection. Preserve static resolution errors and dynamic fallback to coarser native levels, then subsampling.

Reserve space for resident packed ranges, dense outputs, in-flight transfer buffers, cache and transient repacking before dispatch. Count shared allocations once and separate holder meshes separately. Bound the number of simultaneous results. Evict unused cache entries or defer work before exceeding the managed budget. Account for the previous holder contents during replacement. Report an explicit budget error if the requested static view cannot fit.

**Exit check** Equal views retain existing resolution and packed size. Disabling one consumer frees only its unique allocations. The planner can produce distinct views for two Scale Mode values without writing either socket. Keep the existing delivery path until step 6.

### 5. Share reads below the node layer

**Complete.** [The shared read tests](../../tests/test_shared_reads.py) exercise one worker transfer across registrations, late identical local requests, cancellation, reload, independent channel and stride selections, and local Dask arrays. The pool holds pending requests only. Blender still supplies the live selection on each refresh. A cancelled client detaches from its transfer. Late partial overlaps queue behind the running transfer and can reuse its cached blocks.

The worker keys decoded blocks by source, array path, axes, layout, dtype, native block index and revision. Single-file readers use file stats. Local Zarr v2 arrays with one storage chunk per Dask block also check the metadata and individual chunk file, including missing chunks. Otherwise the cache key includes the opening's registration. Anonymous arrays share only within the queued batch by array identity. The [measurements](ram_baseline.md) compare physical reads before and after this change.

Start with identical planned reads within one holder. Extend `ReaderPool` to queue work across registrations and route a batch back to multiple consumers. Keep one worker initially. Replace slot-local cache ownership with bounded entries keyed by compatible reads. Attach waiters to queued and in-flight misses. A cancelled waiter leaves other waiters intact. Cancel the underlying work only when nobody still needs it.

First deduplicate identical selected blocks. Then coalesce overlapping requests at the native chunk boundary, before channel slicing or stride where supported. Verify reader-specific chunk geometry. Fall back to independent reads for readers that cannot establish safe equivalence. Keep local NumPy and Dask reads in process and use the same result-routing rules. Preserve synchronous render and initial-load completion, interactive debounce, restart and histogram work.

**Exit check** Two cold requests for the same stable chunk perform one physical fetch, even across holders. Partial overlaps fetch the union. Differing channel or stride selections produce correct distinct values. Reloading changed data cannot return an old cached block.

### 6. Commit independent results safely

**Complete.** [Delivery tests](../../tests/test_ram_delivery.py) verify that moving a surface leaves the volume in place, reads just the changed crop and rejoins the resident range without another read. A consumer’s first nonzero peak can keep its output separate after crops converge. The holder compares normalized bytes for compatible layouts and updates offsets after successful packing. The two independent slots in the [baseline](ram_baseline.md) now use 64 vertices together.

The live stream checks the registration, instance pointers and current Blender requests before applying a completed batch. Changes during a read can invalidate that batch. The next refresh replans from Blender. A holder still commits a complete batch together, including mixed local and file results.

Move pending state, errors and normalization history to the consumer. Remove the shared resolution and crop fallback when independent delivery is ready. Protect shared raw arrays from in-place normalization. Pack equal final samples once per holder and point all matching nodes at that range. Split ranges when results diverge. Retain the previous packed data for unchanged consumers and update all affected offsets after resizing.

Before publishing, validate the instance, binding generation and current view again. Discard obsolete completions after scrubbing, deletion, replacement or undo. Stage mixed local and file results before mutating Blender. On failure keep the last valid graph and data. Release job resources, shared memory and obsolete waiters on cancellation, reader restart, scene close and unregister.

Enable node-local affine edits here. Remove source-ID propagation from `update_affine`. Validate before changing Blender, keep the holder bounds fixed for a calibration-only edit and replan the affected view. Reuse resident samples when the requested blocks and sampling remain valid. A transform change alone never invalidates physical chunks. Reject a late result if the change requires a different view. For file-backed nodes, update placement without reopening the source or regenerating artifacts.

**Exit check** Changing the surface affine leaves the volume matrix and its request unchanged, even if both previously shared a packed range. A late result cannot overwrite a replacement. A failed append leaves existing consumers readable. Camera rendering waits for the requested frame. Undo and redo rebind from Blender without stale pointers.

### 7. Simplify the API and GUI together

The editor no longer copies imports between trees or matches bound nodes by path, name and channel. Separate calls can now share compatible reads and packed ranges. Today a full reload disables extra slots omitted from the model. Test that independent scripted consumers survive recipe reloads when the reader can collect them directly from Blender. Update [the editor](../../microscopynodes/blender_objects/editing.py), [object methods](../../microscopynodes/blender_objects/multichannel.py), [node methods](../../microscopynodes/nodes/geometry/utilities/_import_access.py), update functions, type contracts, examples and generated reference inputs together. Migrate repeated calls intended to reuse a node to retain the returned wrapper or select `obj.sources[name]`.

Keep default GUI recipes simple. A volume and a surface each create their own import using the same input description. Continue preparing one compatible file artifact when possible. Verify file-backed reuse and offline cache behavior before removing the old reuse path. Keep graph and recipe identifiers needed for reload, material slots, animation and legacy scenes. Remove reader dependence on them. Remove any remaining calibration grouping by source ID. Update the GUI, public signatures, stubs, examples and migration notes to describe node-local edits.

**Exit check** GUI load, `micn.load`, incremental append and independent scripted construction yield equivalent data, read counts and budget behavior. Reopening a file requires no new persistent registry. Raw node access, custom paths and edited shader branches survive.

## Targeted validation

- Extend [chunk reads](../../tests/test_read_chunks.py) and [shared pool](../../tests/test_shared_pool.py) with deterministic read counters, overlap, cancellation, cache invalidation and constrained budgets.
- Extend [RAM reload](../../tests/test_ram_reload.py) and [array tests](../../tests/test_array_api.py) for mixed reads, no viewport, scrubbing, render blocking, interrupted jobs and retained anonymous arrays.
- Extend [named objects](../../tests/test_named_objects.py), [geometry editing](../../tests/test_geometry_api.py) and [node updates](../../tests/test_node_updates.py) for duplicate labels, independent instance replacement, same-node fan-out, stale results and independent affine edits. Cover both grid and label imports, non-axis-aligned matrices, linked and animated legacy graphs, save/reopen, offline updates and holder-origin shifts.
- Test two nodes reading the same file with different affines. With culling disabled, verify one compatible read and two placements. With culling enabled, verify independent visible regions, one fetch per overlapping chunk and correct replanning when a transform changes during an in-flight read.
- Update [pipeline parity](../../tests/test_import_pipeline.py), [public contracts](../../tests/test_public_api.py) and [type examples](check_types.py) during the API cutover. Check that the removed node-as-input forms fail clearly and `read_grid` still supports explicit processed dependencies.

Next, simplify API and GUI binding and reload behavior in step 7. Keep checking both physical reads and packed vertices against the [phase 1 measurements](ram_baseline.md).
