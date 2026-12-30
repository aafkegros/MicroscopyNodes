# Streaming label meshes with a shared mesher

**Status** Phase 1 implemented. The [shared mesher](../../microscopynodes/io/mesher.py) supports both backends and the file exporter uses it. RAM delivery and public selection remain planned in the following phases of this extension to the [RAM reader design](ram_rewrite.md).

## Decision and scope

Separate **where the result goes** from **how it is meshed**. Both the reader and the file exporter call the same `LabelMesher` in a separate module. Keep one shared RAM limit and the dataset-oriented GUI. Blender owns the applied settings, current geometry and channel wiring.

| Storage | Default backend | Explicit alternative | Destination |
| --- | --- | --- | --- |
| In RAM | Single-call OpenVDB | zmesh | Reader → shared memory → Blender mesh → Split to Instances |
| Temporary, project or custom directory | zmesh | Single-call OpenVDB | Cache exporter → OBJ and CSV → existing file import group |

Keep zmesh installed and preserve its existing file cache behavior. No automatic switching according to data size, speed, memory pressure or library availability. The user can choose the other backend explicitly. Switching backends can change surface placement, topology and measurements.

In the follow-up Dino comparison, single-call OpenVDB was faster than zmesh in 27 of 28 nonempty channel/region pairs and had a lower peak memory increase in 18. The 223-label s3 chromosome overview took 40 ms with single-call OpenVDB, 151 ms with one VDB call per label and 49 ms with zmesh. These medians include Blender upload and evaluation. The tests used one process. Repeat them across the worker boundary before setting production limits.

## Proposed user contract

```python
# Explicit opt-in for a label array. Keep the existing temporary file default.
ds = micn.add_labels(labels, cache_option="IN_RAM")

# Use an existing dataset and select a pyramid level independently per import.
with ds.multichannel("Segmentation") as obj:
    raw = obj.import_mesh(path, channel=1, cache_option="IN_RAM",
                          resolution="dynamic", mesher="openvdb")
    obj.add_channel("Chromosomes", mesh=raw.o.geometry)
```

- The GUI's Label Mask checkbox and `micn.recipes.labelmask` build the existing label recipe with its ID shader. A custom `add_channel` still takes a mesh and the caller's choice of shader.
- Keep `DatasetModel.from_labels` and `add_labels` file-backed by default. For `import_mesh` and the recipe, inherit the holder policy when omitted. This intentionally replaces today's temporary-file fallback on RAM holders. Existing saved file bindings remain file-backed.
- Match grid resolution semantics. In RAM, omitted or `None` and `"dynamic"` allow adaptive selection. An integer pins a native level. File exports continue to require a fixed level. Keep `mesh_resolution` separate from pyramid resolution. Its effect on simplification is backend-specific.
- Output one geometry **instance** per nonzero ID in the loaded region. Disconnected pieces with one ID stay together. No Blender object per ID. Cropped objects are closed at the loaded edge and may be incomplete. Quantitative workflows should use an uncropped, appropriate fixed level.

## Phase 1. Build the shared mesher and verify file compatibility

### Module and interface

Add `microscopynodes/io/mesher.py` alongside the array helpers. Keep it importable from the isolated reader with no bpy, extension registration, scene access, file writing or Dask scheduling. Load the selected native library lazily. Define the backend names once as a typed literal. The following is the proposed internal calling convention.

```python
# The caller resolves the backend before dispatch. Both paths accept either value.
mesher = LabelMesher(backend="openvdb", mesh_resolution=0)
mesh = mesher.mesh(labels_xyz)         # combined arrays for the reader

mesher = LabelMesher(backend="zmesh", mesh_resolution=0)
for oid, vertices, triangles, quads in mesher.iter_objects(labels_xyz):
    ...                                # file exporter writes each OBJ object and CSV row
```

- Both entry points take one dense XYZ region in local voxel coordinates. Neither applies the channel affine. Return contiguous float32 vertices, int32 triangle and quad indices, and one integer `oid` per vertex for the combined result. Empty face types have shapes (0, 3) and (0, 4). An empty frame is successful. Check index and Blender loop-count limits before narrowing.
- Keep one extraction implementation per backend. zmesh can stream parts directly to the file writer and combine them with adjusted indices for RAM. OpenVDB produces a combined mesh directly. For files, group its faces and vertices by ID once and remap to local indices. Avoid scanning the whole mesh per ID. The writer owns OBJ offsets, CSV order, progress and cache paths. Neither adapter remeshes.
- Move common ID validation out of [the cache exporter](../../microscopynodes/io/cache/labelmask.py). Keep categorical samples in their native dtype through [block assembly](../../microscopynodes/streaming/multiscale.py). Validate byte order, finite whole numbers and nonnegativity before conversion. Zero is background. Preserve the existing file ID range. RAM must reject IDs exceeding Blender's signed int32 attribute range. Test sparse IDs above 2²⁴. Only binary masks become floats. No intensity normalization, interpolation or histogram. Require a categorical pyramid and nearest sample strides.

### Single-call OpenVDB

1. Find occupied IDs and XYZ boxes together using bounded slabs of constant-label X runs. Merge partial bounds across slab borders. Assign a dense temporary slot per ID, independent of the ID's numerical magnitude. All islands of one ID share a slot.
2. Place each cropped binary mask into a disjoint region of **one** sparse `openvdb.FloatGrid` using `copyFromArray(..., ijk=...)`. Leave a zero guard band around every slot so touching objects each get a closed surface. Keep their true XYZ origins. Release each temporary mask after copying. No VDB file is written.
3. Use a compact 3D arrangement of slots to bound coordinate magnitude. Check VDB index limits and float32 position precision before placement. Reject unsafe layouts explicitly. Never allow a rounded coordinate to assign a vertex to the wrong label.
4. Call `convertToQuads(0.5)` once per nonempty delivery at full mesh detail. For reduced detail, use one `convertToPolygons` call with calibrated adaptivity and retain both triangles and quads. Verify the mapping from existing detail settings before enabling reduced detail. Do not equate zmesh reduction factors with OpenVDB adaptivity.
5. Recover slot indices from vertex coordinates in vectorized NumPy operations. Undo slot translations, restore original IDs from the lookup and validate that every polygon belongs to one slot. Correct winding for positive-inside binary masks. Apply crop origin, sampling step and affine only downstream. No per-ID meshing or mesh retrieval loop.

### zmesh and the file path

Keep the existing multi-label Marching Cubes call with `close=True`, undo the padding once and preserve reduction and error settings. Retrieve each ID once and release its native data promptly. Use the same code for a RAM override. Preserve legacy zmesh OBJ/CSV names and cache paths. Give OpenVDB a separate cache namespace including the backend and simplification setting. Resolve the same template for cache checks, export, metadata and Blender binding. Serialize the resolved backend in the [file worker request](../../microscopynodes/io/cache/process.py).

### Acceptance

Test both backends through both output adapters on touching IDs, disconnected pieces, large sparse IDs, non-native byte order, crop boundaries, empty frames and invalid labels. Check per-ID bounds, orientation, closed surfaces, mixed face indices, CSV correspondence and cache separation. Test OpenVDB with many slots and one extraction call. Compare zmesh files against existing fixtures. Keep tests independent of design files. Confirm no change to default file exports before starting RAM integration.

## Phase 2. Plan requests and enforce one shared budget

Extend [request discovery](../../microscopynodes/streaming/grid_requests.py), [stream grouping](../../microscopynodes/streaming/dataset.py) and [scene budgeting](../../microscopynodes/streaming/handlers.py). Preserve existing grid behavior when there are no label consumers.

- Use the existing `grid` and `label_mesh` products. A single source binding may produce both. Read Include, visibility, scale, frame and affine from the live import instance. Follow existing object dependencies and use the same scene projection. Without a usable viewport, plan an uncropped view. A label-only stream must work without any grid.
- Share decoded native blocks where the reader already proves identity. Share a mesh only for identical source revision/opening, channel, frame, level, stride, sampled extent, included blocks, resolved backend and simplification. A different affine can reuse local mesh coordinates when the actual sample selection is identical. Deduplicate equivalent consumers within a holder. Count different outputs separately even when they share reads. Never share a mutable Blender helper across holders.
- Keep the current fair split across active holders and distinct visible deliveries. Keep the existing global decoded-block cache allowance of one quarter. Reserve previously committed samples, suspended data, outstanding replies and overlapping replacements once by identity, including work from superseded requests until it is released.

### Admission and backpressure

For a delivery share B, use the remaining 75% after cache reservation. Track **simultaneously live** bytes by phase. Apply the existing grid fit checks unchanged. For labels, start with the existing conservative 24 bytes per voxel planning screen plus a decode block, then check the actual label stages below. The screen alone cannot predict mesh complexity.

| Stage | Charge to the shared budget |
| --- | --- |
| Read | Resident results, decoded batch outside the LRU, native dense crop, anonymous input transfer if needed |
| OpenVDB preparation | Live native input, slab and ID tables, largest temporary mask, sparse grid leaves and tree overhead |
| OpenVDB extraction | Sparse grid, native meshing workspace, output arrays, slot decoding and winding conversion scratch |
| zmesh override | Live input, padded copy, native triangle storage, extracted parts and concatenation buffers |
| Transfer | Retained worker arrays, shared segment, any detached parent copy, prior results still held |
| Commit | Old and staged mesh payloads, temporary upload arrays and any waiting results |

For V vertices, T triangles and Q quads, the raw payload P is **16V + 12T + 16Q bytes**. This includes XYZ and one int32 ID per vertex. Budget Blender polygon starts and any merged corner-index scratch separately. Include alignment and protocol overhead. Reserve at least P for a committed helper using live vertex and face counts. Charge actual extra copies during handoff. Release reservations on replacement, suspension cleanup or deletion. Count holder XYZ positions separately. Avoid adding the same reserved bytes again through both the pool and stream accounting. Blender edges, evaluated instances, render data and GPU allocations remain outside the streaming limit. Describe that distinction in the existing preference tooltip.

1. Estimate complexity during the bounded slab scan. Count nonzero-to-background boundaries and both sides of nonzero label changes. Include crop edges. For OpenVDB, estimate active leaves after separation and check the growing grid's memory use between insertions. Sparse placement avoids allocating the entire virtual extent. Widely scattered labels can still require large masks. Calibrate separate scratch allowances for each backend using compact, fragmented and checkerboard fixtures. Record worker peaks and a safety margin.
2. Admit one native meshing job at a time. Reserve its estimated peak alongside other outstanding work. Reduce decode concurrency or trim evictable cache first. Queue work that fits alone but temporarily conflicts with another delivery. Do not coarsen solely because another job is about to release its staging buffers.
3. Pass the available workspace and payload limits to the worker. Check them during mask insertion or zmesh extraction, before native meshing and again using actual result counts before transfer. Release masks and native state promptly. Reject incomplete or oversized results with a distinct budget outcome. No truncated IDs or partial geometry. A single native extraction cannot be hard-capped or cancelled mid-call. Check cancellation on both sides of it. Measure actual overshoot.
4. For dynamic requests, retry the next coarser native level, then the existing aligned stride fallback. Remember the failed candidate for that view, frame, configuration and budget to prevent repeated attempts on idle ticks. For pinned levels or exhausted fallbacks, preserve the last good output and explain how to reduce the view or raise the limit. A blocked label must not stall unrelated grids.
5. Test one and multiple holders, duplicate imports, grid plus label from the same source, disabled imports, changing budgets, pinned overflow, dynamic fallback, orphaned replies and old/new overlap. Assert the reservation ledger at each stage. Separate deterministic accounting tests from process RSS measurements.

## Phase 3. Transfer variable-sized results

Extend [ReaderProcess and ReaderPool](../../microscopynodes/streaming/reader_process.py) and [the worker](../../microscopynodes/streaming/reader_worker.py) without importing bpy into the worker.

- Keep fixed-size grid replies and histogram refinement intact. Start with one label delivery per transfer. Use the same queue, cancellation flags, cache and registration lifetimes. Interleave pending grids between label jobs. Reuse cached native blocks for compatible reads.
- For a label job, the parent supplies a cancellation/control segment and a maximum payload. The worker reports a bounded size offer with request ID, resolved backend, vertex/triangle/quad counts and maximum ID. Keep extracted arrays in the worker until the parent accepts or discards the offer. Validate counts, byte arithmetic, current generation and reservations before granting an exact-size parent-owned shared segment. Copy vertices, triangles, quads and IDs directly into four validated ranges. Allow zero-length ranges. Return a completion acknowledgement before reading. An empty result needs no payload segment.
- Implement offer, grant, discard and completion as nonblocking states in the existing poll loop. Drain or reject stale offers even during supersession. Never leave a worker waiting for a grant after cancellation. Check cancellation between reads and IDs. Keep the timeout/restart path for a stuck native call. Only the parent unlinks segments, including on crash, file load, unregister and shutdown.
- For anonymous NumPy/Dask arrays, use the existing local planner to assemble the native crop, then hand it to the same worker via shared memory. Do not pickle lazy graphs, silently cast to float32 or mesh on Blender's main thread. Recheck online access before dispatching remote reads.
- Pass Blender’s bundled OpenVDB module directory to the isolated interpreter alongside installed wheel paths. Verify native dependencies and imports on macOS, Linux and Windows without importing bpy. If a selected library cannot load, report the failure for that job and leave other backends and grid reads usable.
- Test both backends in the real isolated worker, direct and anonymous reads, malformed headers, early and late cancellation, stale frames, worker death, retry, cleanup and concurrent grid traffic.

## Phase 4. Bind and persist Blender geometry

- Extend [Import Microscopy Meshes](../../microscopynodes/nodes/geometry/utilities/import_microscopy_meshes.py) with a RAM branch and a hidden object socket for its mesh helper. Keep the file branch and existing Geometry output. Resolve the helper from Blender on every refresh. Keep actual topology out of the holder's vertex-only volume buffer.
- Create one managed, non-rendering helper per distinct live mesh delivery. Use Object Info in original space, Split to Instances by integer point ID and store the resulting group ID as instance `oid`. Verify dependency graph evaluation while hidden and avoid parenting cycles. Compose the crop origin and level step with the node's affine exactly once. Preserve linked transforms, Include and downstream sockets.
- Stage a replacement mesh with bulk writes to `position`, `.corner_vert`, polygon starts and `oid`. Write triangles then quads, with polygon starts at 3i and 3T + 4j respectively. Update edges and validate before swapping. Check the current request again before commit. When shared consumers diverge, rebind only the changed consumers. Release only owned, unreferenced helpers. Keep user-owned data intact.
- Use Blender links as the source of truth on save, duplication and reopen. Keep the last successful mesh visible offline. Restart RAM Reader should reopen available file sources explicitly and leave unavailable arrays suspended. Keep grid packing and compaction limited to grid nodes. Test partial reload, deleted nodes, changing storage and saved mixed scenes.
- Keep label colors tied to original IDs. Use the existing revolving palette. Do not rescale a custom ramp to the maximum in each crop or rewrite shader branches on frame changes.

## Phase 5. Enable GUI and Python together

Use `mesher: Literal["openvdb", "zmesh"] | None = None` on label-specific convenience calls, the label recipe and `import_mesh`. Carry the choice per label channel in dataset configuration. In Blender, store Auto or an explicit selection on the import node and read it back for reload. Auto follows the current storage policy. An explicit choice survives a storage change. Resolve once when preparing a request and include the result in worker jobs and mesh reuse keys. A backend change rebuilds only the affected label product, preserving graph links and shader edits. Treat older file nodes as zmesh. Keep the existing GUI workflow with Auto as the default. Do not introduce a second RAM limit or a backend option on grid-only calls.

Remove file-only checks in the models, recipes, editing session, stream constructor and panel once the earlier phases pass. Widen storage and resolution type hints. Update source discovery, request preparation, binding, node updates, restart and reload to discriminate by product rather than assuming every RAM node has grid sockets. In particular, include label recipes in the initial pending view and preserve mixed file and RAM datasets.

### Labelmasking controls

- Remove the **Meshing density of surfaces and masks** preset control (Actual, Fine, Medium, Coarse) from [preferences](../../microscopynodes/ui/preferences.py). Keep the algorithm preference as the initial choice for new imports. Preserve the existing Python and saved-file interpretation of `mesh_resolution` separately from the new controls.
- When any channel in `MiN_channelList` has Label Mask enabled, draw **Labelmasking:** once at the bottom of the [On load box](../../microscopynodes/ui/panel.py), below Scene and Slicing and before Cache. Hide the entire section when the last mask is unchecked. Apply the panel choice to all label masks being loaded, leaving surfaces and volumes alone. Enable editing with the data controls, including data-only reloads.
- Show the parameters for the effective algorithm, including when Auto resolves after a storage change. Keep the other algorithm's values out of the request and cache key.

| Algorithm | Controls | Meaning |
| --- | --- | --- |
| Marching Cubes (zmesh) | Reduction Factor, Max Error | Pass the literal integer reduction factor to zmesh. Zero disables simplification and hides Max Error. Express the error bound in sampled voxels because the mesher operates on a unit grid. |
| Dual Contouring (OpenVDB) | Adaptivity | Use a 0–1 slider, default 0 for full-detail quads. Positive values allow adaptive triangles and quads. Keep the isovalue fixed at 0.5 for binary masks. |

[zmesh](https://github.com/seung-lab/zmesh) simplifies after extraction. Its current binding has no marching step or adaptivity argument. A literal **Step Size** would require nearest-neighbor subsampling before extraction, adjusting placement and accepting that small labels may disappear. Defer that separate sampling decision. [OpenVDB adaptivity](https://www.openvdb.org/documentation/doxygen/VolumeToMesh_8h_source.html) changes polygon density without changing the input samples.

Persist the applied algorithm and active parameters on the import node. Restore them on reload. Include the resolved values in worker requests, cache paths and mesh reuse keys. A settings-only update must leave the applied mesh intact. Test toggling the first and last mask, switching algorithms, changing one parameter at a time and reloading without forcing an overwrite.

Use the current dataset workflow and shared RAM control. Show the effective level, label count and any budget fallback. Keep the separate masked file reload feature unchanged. Cover ordinary loads, settings-only updates, manual graphs, time changes, storage switches, individual affine edits, render waits, cancellation and explicit restart.

## Phase 6. Validate the decision

Run targeted integration tests on generated local pyramids first. Extend the [Dino baseline](labelmask_zmesh.csv) to both reader backends and repeat it manually on s3 and s4 overviews and matched s2/s1 crops. Include EM plus labels, several labels, fast pans and a fragmented high-surface-area input. Record decode, native meshing, extraction, transfer, Blender write and evaluation times separately. Measure reader and Blender peaks independently and account for shared mappings without double counting. Report main-thread stalls and peak overshoot alongside the chosen level.

Verify the four storage/backend combinations, including explicit overrides, Auto on storage changes and reopening older file caches. Keep chunk-level mesh caching, automated backend selection by performance and removal of zmesh out of scope.
