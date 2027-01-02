# Progressive RAM loading

[RAM streaming](ram_rewrite.md) · [Labelmask pipeline](ram_labelmask.md) · [Remote read benchmarks](virtual_rechunk.md)

## Decision

All five phases are complete. Interactive timeline changes use the same latest-request behavior during playback and manual scrubbing. See [Timeline scrubbing](#timeline-scrubbing) for its playback limit.

An interactive **new** RAM dataset in Dynamic mode may show an inexpensive native preview and then refine through each eligible native level to the current target. The first useful view should include all enabled products, including grids, surfaces and labelmasks. The cost of the preview is extra work. Measure time to first interaction and time to the target separately.

Blender owns the applied geometry, offsets, mesh slots, affine, input controls, shaders and requested scale mode. Keep pending work in the existing streaming session. Never write a preview resolution back to the Scale menu, create a second dataset or duplicate the graph. Use the existing Dask reader, decoded block cache, shared input budget, mesh safety checks and holder. The shared RAM Loading switch below the budget defaults to **Progressive Resolution**. **Target Resolution Only** goes directly to the current target and bypasses any remaining intermediate levels during refinement. Both modes respect Dynamic resolution, culling and the shared budget. Fixed-scale imports remain fixed.

| Situation | Intended behavior |
| --- | --- |
| New interactive Dynamic RAM import, Progressive | Start at a cheap overview if worthwhile, then advance one native level per update |
| Navigation in an attached Dynamic RAM dataset, Progressive | Keep covered samples or finish one inexpensive overview, then load the settled target directly |
| New timepoint in an attached Dynamic RAM dataset, Progressive Resolution | Preview the requested timepoint inside the current crop when worthwhile, then load its target |
| Fixed level, synchronous Python, background or render | Wait for the requested result |
| Explicit data replacement, append or restart | Retain usable geometry until replacement succeeds |
| Reopen a saved scene | Show the saved holder, resume on explicit Restart RAM Reader |
| File-backed imports | Keep the existing export path |
| Mixed storage | Preserve file readiness requirements and limit preview work to eligible RAM products |

## Phase 1. Select the preview

Compute the ordinary Dynamic target first. The additional planner takes that plan, the same native levels in finest-first order, current frustum (including slice constraints), per-input budget and any rejected meshes. Return a separate preview plan or no preview. Use existing block selection, origin, step and clipping, with no reads, scene writes or reader submissions. Leave the live import path unchanged during this phase.

Start with these internal heuristics, subject to measurement.

- Limit preview samples to 8 MiB at the native dtype and to the existing per-input allocation, whichever is smaller. Count the dense crop as for the normal target.
- For remote data, limit the preview to 256 estimated storage reads. Use the physical chunk layout for unsharded Zarr, including ragged edges and grouped Dask blocks. Use logical block counts as a proxy where the physical layout is unknown. This is a cold estimate. Cache hits, retries, compression, sharding and connection speed affect actual costs.
- Score each view by its fraction of the byte ceiling and, remotely, the read ceiling. Use the larger fraction. Skip targets within both ceilings. Select the finest eligible coarser native level with at most a quarter of the target score. This is a relative work heuristic, not a latency prediction.
- Skip culled views, single-level data and generated strides. Never synthesize a preview by subsampling the same backing array. Skip invisible and rejected candidates. If no suitable overview exists, keep the normal target.

Validate against Dino overview and narrow views, different budgets, local arrays and a synthetic thin-chunk pyramid. Compare the preview selector's estimates with measured cold reads for both products. Keep measurement scripts independent of runtime imports from design files.

### Phase 1 measurement

One full-view run on [FIBSEM_dino_masks.zarr](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr) with a 64 MiB input allocation per independent test. The probe opened s2 through s4, used the existing remote Dask layout and called `Plan.read` with a fresh decoded block cache for each result. Counts are calls to `RemoteStore.get` after opening metadata. The timings include read, decode and XYZ assembly. They exclude metadata discovery, meshing, process transfer and Blender updates. Server and network caches may be warm.

| Level | Logical blocks | Estimated reads | Observed per channel | Volume (0) | Chromosomes (1) |
| --- | ---: | ---: | ---: | ---: | ---: |
| s4 preview | 32 | 232 | 232 | 0.50 s | 0.42 s |
| s2 target | 1,044 | 8,316 | 8,316 | 14.57 s | 14.39 s |

s3 fits the byte limit but would require 1,044 reads. The read ceiling therefore selects s4. Each pyramid level has separate storage keys, so the preview adds work before the final result. The [remote mixed load](#remote-mixed-load) measures end-to-end responsiveness after integration.

## Phase 2. First interactive commit and refinement

Choose previews only for eligible modal loads in the import pipeline. Resolve placement, timing and calibration from the original dataset. Stage a complete first view with the usual products, sharing equivalent deliveries. Channels that already have a cheap target use it directly. Publish once through the existing dataset construction hooks, attach the stream and return control to the user.

Invalidate the temporary planning decision on attachment so an unchanged viewport still requests refinement. Let the next normal scene refresh recompute targets from Blender, including current Include inputs, transforms, visibility, frame and budget. Keep the resident preview visible until the complete replacement passes the current-request checks. Avoid repacking the holder per individual channel. Report the resident and requested levels separately while refining. A failed refinement should retain the last complete holder and report the failure without a retry loop.

### Phase 2 implementation

The import pipeline opts in only for modal, new Dynamic RAM datasets in the UI. Each delivery selects its own overview during preparation. Attachment clears the temporary choice and invalidates the view for preview deliveries. Registration and the existing scene timer then select the target from live nodes, even without navigation. A completed grid or label result waits in the stream until its siblings are ready. A changed request supersedes that result. Every step uses the same holder, bindings and reader registration.

After each successful delivery, compare the resident voxel spacing with the new Dynamic target. Select the next finer visible native level between them that fits the current budget. For Dino with a full-view target of s2, the expected sequence is s4 → s3 → s2. The initial preview ceilings only apply to s4. Keep no queue of future levels. When the target becomes coarser, go directly to it. When a mesh exceeds the safety limit during refinement, stop that mesh at a safe level for the current view while other products continue. Synchronous requests and renders bypass intermediate levels.

Targeted tests in `tests/test_progressive_loading.py` drive the timer manually with a small four-level Zarr pyramid and the real reader process. They cover shared volume and surface inputs, label meshes, a failed refinement, changes to Include and budget, and imports that bypass previews.

## Phase 3. Visualization and calibration

Each provisional peak normalizes only its own level. The target establishes the first nonzero peak used for later views. The raw grid multiplies packed values by Original Maximum, independent of the display bounds. An explicit override of that multiplier also changes the raw output.

Initialize contrast, alpha, surface threshold and other visualization defaults once when building the dataset. Blender owns them from then on. Streaming never writes these controls, even when they still match the original defaults. A preview-derived threshold can be less suitable for the target distribution. Users can adjust it directly in Blender.

Update Original Maximum, VDB Minimum, VDB Maximum and the existing histogram display from target data. Large targets first use a sampled histogram, then the full histogram from the reader. Both updates leave visualization settings alone. No comparison values or edit tracking are needed. Label meshes retain integer IDs, the existing color mapping and the applied mesher configuration. The holder applies the new crop origin and voxel size once.

## Phase 4. Integration and failure checks

### Coverage

The integration tests in `tests/test_progressive_loading.py` run a real reader process and drive the modal ticks in standalone Blender. They cover cancellation before publication, navigation after a grid arrives but before the matching mesh, changes to Include and budget, a cached VDB sibling, two holders with different per-channel targets, live source replacement, grid and mesh failures, complexity fallback, deletion, history, offline reopening and a still render during refinement. A synchronous refresh and render both go directly to the target.

A saved preview contains its packed samples and Blender sockets. Opening it needs no source access. Restart RAM Reader resolves the applied bindings again. Undo and reopening can restore a coarser peak. On the first restored grid delivery, compare its sampling step with the saved Voxel Size. If the requested grid is finer, measure its peak again. This rule also applies to a saved coarse view that was already final when saved. No preview marker is persisted. Ordinary navigation in a running stream retains the established first-signal peak.

### Remote mixed load

Run [progressive_probe.py](progressive_probe.py) once with `PROGRESSIVE` and once with `SINGLE` in separate standalone bpy processes. The probe reads [Dino masks](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr) over HTTPS. Channel 0 is a volume and channel 1 is the chromosome labelmask with OpenVDB. The full view has a 128 MiB shared native input budget, 64 MiB per channel, targeting s2.

| Measurement | Progressive Resolution | Target Resolution Only |
| --- | ---: | ---: |
| Metadata and request setup | 0.41 s | 0.32 s |
| First attached view | 2.32 s (s4) | 31.82 s (s2) |
| Target attached and evaluated | 34.48 s | 31.82 s |
| Finished including full histogram | 35.26 s | 32.60 s |
| Holder write at s4 / s3 / s2 | 11 / 75 / 491 ms | — / — / 505 ms |
| Baseline host RSS | 295 MiB | 294 MiB |
| Peak increase in host RSS | 946 MiB | 1,063 MiB |
| Peak reader RSS | 572 MiB | 604 MiB |
| Largest simultaneous host increase plus reader RSS | 1,440 MiB | 1,667 MiB |

Timings start after metadata discovery. The first view includes the modal handoff and a Blender view-layer update. This approximates when interaction can resume and excludes viewport drawing. Progressive packing finished at 1.64, 5.23 and 34.01 seconds. The final holder contained 10,632,670 vertices including packed grid storage. Its roughly half-second synchronous write can still interrupt interaction.

One run per mode shows the trade-off in this case. The first view arrived about 29.5 seconds earlier and the target about 2.7 seconds later. Network and server caches may vary. RSS samples taken roughly every 50 ms can miss short spikes and count shared mappings twice. The budget limits input samples only. Decoding, float grids, old and incoming geometry, worker buffers and Blender evaluation all contribute to the observed overlap. These samples do not establish which mode uses less memory in general.

## Phase 5. Navigation experiments

### Shared setting

The panel and the storage foldouts of Import Microscopy Volume and Import Labelmask all edit the same Blender preference, just like the streaming budget. **Progressive Resolution** is the default. **Target Resolution Only** keeps the existing debounce and cancellation behavior. The log and import nodes distinguish the level Blender is showing from the preview or target being prepared. Final means the applied resolution for the current view and budget, which may be coarser than the finest native level. The stored enum identifiers remain `PROGRESSIVE` and `SINGLE`. Neither option changes the selected scale on a node.

For an interactive pan with an established Dynamic result, derive the new target from Blender on each view change. When a full native overview meets the existing preview cost and budget limits, keep the current crop if it still covers the view. Otherwise request that overview once across overlapping moves. A full overview can include offscreen data, so skip this optimization when slice culling is enabled. Cheap targets and pyramids without a sufficiently cheap overview use the ordinary path.

After 150 ms without another move, finish any pending overview and go directly to the latest target. The deadline lives only in the streaming session. Switching to Target Resolution Only or making a synchronous request bypasses the wait. Navigation shares the existing staged grid and mesh delivery and keeps the established normalization peak. It never writes visualization controls.

### Timeline scrubbing

Use the evaluated holder timing and each source’s frame bounds. A new source timepoint invalidates spatial coverage even when all visible blocks have the same coordinates. Select one cheap native preview of that timepoint within the current frustum and slice. Use the same 150 ms settling delay as a pan, then go directly to the target. The delay starts with the request, so a slow overview can refine immediately after it arrives. Keep the existing debounce and supersede obsolete work as the user scrubs. The previous timepoint can remain visible until a replacement is ready.

If the initial import is still refining, a new preview stays provisional and continues through eligible native levels so the first target can establish the normalization peak. Subsequent timepoint changes preserve that peak. Target Resolution Only, synchronous reads and renders go directly to the requested target. The log shows source timepoints separately for displayed and incoming samples.

### Playback limit

During interactive playback, a change of source timepoint supersedes an unfinished read or mesh. Repeated changes can leave the last committed timepoint visible for the entire playback. Uncached grid reads have a 40 ms debounce before loading, and reading and meshing take additional time. The 150 ms settling delay governs refinement after a preview is requested.

In a standalone Blender check using the four-level time-series fixture, 60 changes at 30 Hz alternated between t=1 and t=2 after loading t=0. Both the volume and labelmask stayed at t=0 for the two seconds of simulated playback. Both reached t=2 at s0 about 0.21 s after stopping. This measures a small local example with manually driven timer ticks. It does not predict a universal playback frame rate.

### Pan comparison

Run [navigation_probe.py](navigation_probe.py) once per policy in separate standalone bpy processes. Use `progressive` and `current` for the two shipping modes. The other policies are isolated comparisons. Add `--remote` for Dino and `--interval .02` for a short pan. The default is 20 steps at 60 ms intervals. The probe drives orthographic projections through the live reader and Blender holder with a warmed starting crop, one volume and one OpenVDB labelmask. It checks final block selection for both products. The local synthetic pyramid has a shared 32 MiB budget and Dino has 24 MiB.

| Pan and policy | Chunks fetched (in cancelled batches) | Mesh builds | Uncovered time | Coverage after stop | Target after stop | Peak RSS increase |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Local, Target Resolution Only | 602 (292) | 1 | 1.63 s | 0.50 s | 0.50 s | 138 MiB |
| Local, Progressive | 88 (0) | 2 | 0.13 s | 0.01 s | 0.66 s | 74 MiB |
| Dino, Target Resolution Only | 2,800 (648) | 1 | 5.20 s | 4.06 s | 4.06 s | 58 MiB |
| Dino, hold until idle | 2,152 (0) | 1 | 5.24 s | 4.11 s | 4.11 s | 51 MiB |
| Dino, overview prototype | 2,574 (0) | 2 | 0.93 s | <0.01 s | 4.13 s | 26 MiB |
| Short Dino, Target Resolution Only | 2,368 (216) | 1 | 4.38 s | 4.00 s | 4.00 s | 55 MiB |
| Short Dino, cancel overview at idle | 2,516 (132) | 1 | 4.80 s | 4.42 s | 4.42 s | 44 MiB |
| Short Dino, Progressive | 2,574 (0) | 2 | 0.91 s | 0.53 s | 4.62 s | 38 MiB |

Finishing the overview matters on a short pan. Cancelling it at idle fetched most of the extra chunks without showing s4. Progressive showed s4 and then s1 on Dino, and s2 then s0 locally. It adds one mesh build when both levels are delivered. The longest measured update in the integrated Progressive runs took 127 ms on Dino and 214 ms locally.

Each row represents one run. Coverage measures whether the packed blocks cover the simulated view after Blender evaluation. It excludes viewport drawing. Counts include successful chunk payloads and omit metadata. Cancelled batches can still populate the shared cache, so their counts are an upper estimate of discarded reads from those batches. RSS is sampled across host and reader every ~40 ms relative to the warm crop. Allocator reuse, shared mappings, missed spikes and network variation limit comparisons.
