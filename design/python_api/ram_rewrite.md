# RAM streaming from individual import nodes

**Status** Steps 1–7 are complete. This follows the [Python API implementation](implementation.md) and [node rewrite](node_rewrite.md).

## Decision

An import node is one consumer of data. Blender owns the configuration of that instance. The reader decides which work it can share, even when two nodes were created independently. A user should never need to locate another tree or pass its import node to save RAM.

**Each import node owns its affine.** Both grid and label mesh imports store their calibration in Blender on the individual group instance. Two nodes can start from the same model, read the same chunks and have different transforms. Every output connected to one instance follows its transform. Older saved graphs retain a migration path for static managed matrices.

## Scripting API

Create one import for each independent input.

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

Passing the same `SourceModel` twice gives the same result and read count as passing the path twice. Reusing the Python object has no special meaning. Where a mesh should follow the **processed output** of a different tree, keep the explicit graph dependency.

```python
with ds.multichannel("Measurements") as mesh:
    signal = mesh.read_grid(ds.volume.channels["Signal"])
    mesh.add_channel("Boundary", mesh=g.GridToMesh(grid=signal, threshold=.5).o.mesh)
```

| Public operation | Intended contract |
| --- | --- |
| `model.sources[name]` | Pre-import view of a `SourceModel`. It describes what to read. |
| `obj.import_grid(path_or_array_or_model, ...)` | Create one import instance per call. Reuse its returned grid socket for fan-out. Repeated labels receive local suffixes. |
| `obj.sources[name]` | Resolve a typed import in this tree, including a pending import or one with no output channel. Resolve duplicate labels without mutating Blender. |
| `channel.import_node` | Resolve the one associated node when possible. A derived output can return `None`. |
| `node.affine` | Read a detached 4×4 NumPy array in absolute XYZ dataset units from the current Blender instance. Editing the array has no effect until applied. |
| `node.update_affine(matrix)` | Validate and update only this instance. |
| `node.update_source(model)` | Stage the replacement data and its model affine together. On success, change only this instance. Preserve downstream links, Include and display controls. Return the same wrapper. |
| `micn.recipes.volume`, `surface`, `labelmask` | Each returns the visualization channel. Access its specific import through `channel.import_node`. |

### Migration

- Use `node.update_source(source)` on the typed wrapper with a file, an array or a `SourceModel`.
- Use `channel.import_node` in place of runtime `channel.source`. The configuration field `ChannelModel.source` remains. Imports created inside a `with` block can be wired immediately. Wait until the block closes successfully before updating them.
- To fan out an import within a tree, reuse its output or look up `obj.sources[name].o.grid`. Use `read_grid(channel)` for a processed result from another tree.

## Boundaries for sharing

- [Editing](../../microscopynodes/blender_objects/editing.py) creates a slot per scripted import, except when retrying a failed binding. [Node updates](../../microscopynodes/blender_state/node_updates.py) change one binding at a time.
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

The original acceptance checks are retained below each step. The [baseline comparison](ram_baseline.md) distinguishes earlier measurements from current behavior.

### 1. Establish reference measurements

**Complete.** [Reference measurements](ram_baseline.md) record backing chunk fetches, dense assembly, memory and holder packing. In phase 1 two holders each fetched the same two chunks. The current reader fetches those two chunks once across both holders. Each holder still owns a separate Blender mesh.

### 2. Put the affine on each import instance

**Complete.** Blender 5.2 exposes no writable or keyframeable matrix socket default. The [affine helpers](../../microscopynodes/nodes/geometry/affine.py) build a collapsed panel with 12 float inputs on each import. The optional matrix link remains available. The [Blender tests](../../tests/test_import_affine.py) cover precision, saved graphs, animation, undo, legacy migration and origin compensation. Step 6 enabled node-local writes.

[Import Microscopy Volume](../../microscopynodes/nodes/geometry/utilities/import_microscopy_volume.py) and [Import Microscopy Meshes](../../microscopynodes/nodes/geometry/utilities/import_microscopy_meshes.py) assemble the first three rows inside their groups with a fixed final row of `[0, 0, 0, 1]`. This preserves shear, reflection and nonuniform scale. Blender holds the translation relative to the holder’s physical minimum. `node.affine` exposes the absolute XYZ matrix. An append compensates existing imports if the origin shifts. RAM applies `holder_relative_affine @ grid_local_transform`.

Reading legacy external matrices leaves them in place. Data reload can migrate recognized static managed inputs. Linked, driven and animated transforms are protected. Settings-only changes leave calibration in place.

**Exit check** A new managed import has no external matrix helper. Two instances of one group keep distinct values across duplication, save, reopen and undo. New and legacy graphs match in world space, including after an origin shift. Reading a saved file-backed transform works offline.

### 3. Collect one request per node

**Complete.** [The collector](../../microscopynodes/blender_state/ram_requests.py) rebuilds the requests from the live Blender trees on every refresh. Each request belongs to one channel of the current reader registration. It carries the original node for delivery, a resolved frame, Scale Mode, holder-relative affine, clip volume and visibility. A pending default recipe has a role in place of its node until attachment. Scripted imports use the exact queued node and the incoming model calibration. The [request tests](../../tests/test_ram_requests.py) cover both paths, duplicated inputs, animated placement and fallback under the RAM limit.

Collection leaves the graph untouched. A disconnected import with Include enabled still requests data. Multiple links from one import make a single request.

The main thread resolves holder timing, evaluated Include, dependencies, Scale Mode, visibility, clipping and calibration. An unresolved transform requests an uncropped view within budget for that instance. Before new recipe nodes exist, the import job stages their requests. Scripted edits already have concrete node targets.

**Exit check** Duplicating, renaming or disconnecting a node has the expected effect without modifying the tree during collection. No visible 3D viewport means full-extent planning within budget, with culling restored when a viewport returns.

### 4. Plan views and memory across holders

**Complete.** [Scene refresh](../../microscopynodes/blender_state/streams.py) evaluates one camera or viewport projection, collects all holders and plans their views before dispatch. Slice cubes remain holder-specific. Within each source slot, equal frame, Scale Mode and voxel-space clip matrices have one [view plan](../../microscopynodes/blender_state/in_memory.py). Each distinct visible group gets a share of the holder budget. Step 7 extends the budget and dense result sharing to matching requests on separate slots.

[Level selection](../../microscopynodes/io/multiscale.py) checks the selected extent, aligned XYZ storage, previous holder positions, partial repacking, dense output, transfer and bounded decode batch. Cache limits are trimmed before the next batch. A staging job replaces its holder in the budget while the previous mesh remains charged. The shared reader permits one transfer at a time. These limits cover managed sample buffers, excluding Blender and third-party allocator overhead.

Each group retains its own plan or error. Neither menu is rewritten. A failed static selection reports a RAM limit error. [Planning tests](../../tests/test_ram_planning.py) cover shared projection, grouping, independent levels, differing crops and replacement pressure.

Active holders share the scene limit. Within a holder, matching requests share a budget allocation. Dynamic requests can use coarser native levels and then stride. Static requests keep the selected resolution or report a budget error.

**Exit check** Equal views retain existing resolution and packed size. Disabling one consumer frees only its unique allocations. The planner can produce distinct views for two Scale Mode values without writing either socket.

### 5. Share reads below the node layer

**Complete.** [The shared read tests](../../tests/test_shared_reads.py) exercise one worker transfer across registrations, late identical local requests, cancellation, reload, independent channel and stride selections, and local Dask arrays. The pool holds pending requests only. Blender still supplies the live selection on each refresh. A cancelled client detaches from its transfer. Late partial overlaps queue behind the running transfer and can reuse its cached blocks.

The worker keys decoded blocks by source, array path, axes, layout, dtype, native block index and revision. Single-file readers use file stats. Local Zarr v2 arrays with one storage chunk per Dask block also check the metadata and individual chunk file, including missing chunks. Otherwise the cache key includes the opening's registration. Anonymous arrays share only within the queued batch by array identity. The [measurements](ram_baseline.md) compare physical reads before and after this change.

The pool queues work across registrations. Compatible file reads share native blocks before channel selection and stride. Anonymous arrays are computed locally. Readers without a reliable equivalence key use independent reads.

**Exit check** Two cold requests for the same stable chunk perform one physical fetch, even across holders. Partial overlaps fetch the union. Differing channel or stride selections produce correct distinct values. Reloading changed data cannot return an old cached block.

### 6. Commit independent results safely

**Complete.** [Delivery tests](../../tests/test_ram_delivery.py) verify that moving a surface leaves the volume in place, reads just the changed crop and rejoins the resident range without another read. A consumer’s first nonzero peak can keep its output separate after crops converge. The holder compares normalized bytes for compatible layouts and updates offsets after successful packing. The two independent slots in the [baseline](ram_baseline.md) now use 64 vertices together.

The live stream checks the registration, instance pointers and current Blender requests before applying a completed batch. Changes during a read can invalidate that batch. The next refresh replans from Blender. A holder still commits a complete batch together, including mixed local and file results.

`update_affine()` changes only the target instance and keeps holder bounds fixed. RAM replans its view and can reuse resident data. File-backed imports change placement without regenerating artifacts.

**Exit check** Changing the surface affine leaves the volume matrix and its request unchanged, even if both previously shared a packed range. A late result cannot overwrite a replacement. A failed append leaves existing consumers readable. Camera rendering waits for the requested frame. Undo and redo rebind from Blender without stale pointers.

### 7. Simplify the API and GUI together

**Complete.** [The shared import pipeline](../../microscopynodes/blender_state/import_pipeline.py) resolves recipe slots and independent inputs from the holder's live trees. A default recipe identifies its bundle socket and verifies that the import still feeds its slicing path. Blender copies custom properties when duplicating nodes, so the socket identifier alone cannot establish ownership. Older files use the channel name recorded on the bundle. A direct wire alone does not establish recipe membership. A full reload can disable omitted recipes and preserves independent inputs, including disconnected or disabled imports. Retrying an interrupted import leaves disabled recipes alone. The one-file panel only checks recipe paths. A staged reload checks the live nodes and RAM registration before applying its result.

The reader uses the live instance and its open data for delivery. Each newly applied data binding has a UUID stored on the Blender node. Copies initially share the same binding and can be replaced individually. Older graphs fall back to their local helper key. The reader resolves these bindings again after undo or a reader restart. Worker jobs receive the source selection without a Blender slot. Matching channel, sampling, view and normalization requests in one holder share one budget allocation and one dense result. Each import keeps its own controls and calibration.

[Reload tests](../../tests/test_recipe_reload.py) cover scripted inputs created before and after a default recipe, GUI reload with a live anonymous array, offline VDB inputs, reopening a file-based RAM input, switching to file storage, and a replacement during preparation. Existing VDB inputs retain their file links. Switching a packed holder to file storage exports its independent RAM grids before changing the holder. A data reload can reopen accessible files from their path, channel and resolution. A lost anonymous array cannot be reconstructed from a saved graph.

**Exit check** GUI load, `micn.load`, incremental append and independent scripted construction yield equivalent data, read counts and budget behavior. Reopening a file requires no new persistent registry. Raw node access, custom paths and edited shader branches survive.

## Targeted validation

- Extend [chunk reads](../../tests/test_read_chunks.py) and [shared pool](../../tests/test_shared_pool.py) with deterministic read counters, overlap, cancellation, cache invalidation and constrained budgets.
- Extend [RAM reload](../../tests/test_ram_reload.py) and [array tests](../../tests/test_array_api.py) for mixed reads, no viewport, scrubbing, render blocking, interrupted jobs and retained anonymous arrays.
- Extend [named objects](../../tests/test_named_objects.py), [geometry editing](../../tests/test_geometry_api.py) and [node updates](../../tests/test_node_updates.py) for duplicate labels, independent instance replacement, same-node fan-out, stale results and independent affine edits. Cover both grid and label imports, non-axis-aligned matrices, linked and animated legacy graphs, save/reopen, offline updates and holder-origin shifts.
- Test two nodes reading the same file with different affines. With culling disabled, verify one compatible read and two placements. With culling enabled, verify independent visible regions, one fetch per overlapping chunk and correct replanning when a transform changes during an in-flight read.
- Update [pipeline parity](../../tests/test_import_pipeline.py), [public contracts](../../tests/test_public_api.py) and [type examples](../../tests/typing/check_types.py) during the API cutover. Check that the removed node-as-input forms fail clearly and `read_grid` still supports explicit processed dependencies.

Compare both physical reads and packed vertices against the [phase 1 measurements](ram_baseline.md).
