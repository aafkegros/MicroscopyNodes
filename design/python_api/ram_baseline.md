# RAM reader baseline

Phase 1 of the [RAM rewrite](ram_rewrite.md). Measured before changing scheduling or allocation, with bpy 5.2.0, Dask 2026.11.0, Zarr 3.4.2 and NumPy 2.3.4.

## Findings

- **Two holders fetched each identical chunk twice.** The first crop read 1,536 bytes across registrations. The same two requests submitted together in one holder read 768 bytes.
- **Sharing reads and sharing the packed result have different effects.** Two independent slots for one channel in one batch fetched the same two chunks as a volume and surface sharing a slot. The independent slots assembled twice as many bytes and packed 128 vertices instead of 64.
- **The existing worker can already share some Dask tasks.** Two channels stored in the same chunk took two fetches for the two-block crop. Their values differed and each needed its own output. Retain this behavior when changing the queue.
- **A slot cannot reuse its sibling’s cached blocks.** The offset crops initially fetched their three-chunk union. Swapping the crops fetched both outer chunks again. Both were already present in the other slot’s cache.

The next useful comparisons are the duplicate reads across holders and the extra reads on a crop swap. A change that only reduces the number of submitted jobs can leave both unchanged.

## Measurements

Each cell with three numbers gives **cold / pan / warm**. All cases delivered two correct node views per step with zero stale deliveries. Each phase rebuilds a view, so a warm hit still exercises assembly and packing.

| Consumer layout | Chunk fetches | Payload bytes | Block cache hits | Cached bytes after delivery | Peak tracked bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Volume and surface, one slot | 2 / 1 / 0 | 768 / 384 / 0 | 0 / 1 / 2 | 768 / 1152 / 1152 | 3456 / 3456 / 3456 |
| Same channel, two slots | 2 / 1 / 0 | 768 / 384 / 0 | 0 / 2 / 4 | 1536 / 2304 / 2304 | 6912 / 6912 / 6912 |
| Same channel, offset crops | 3 / 2 / 0 | 1152 / 768 / 0 | 0 / 2 / 4 | 1536 / 2304 / 2304 | 6912 / 6912 / 6912 |
| Different channels, same chunks | 2 / 1 / 0 | 768 / 384 / 0 | 0 / 2 / 4 | 1536 / 2304 / 2304 | 6912 / 6912 / 6912 |
| Same channel, two holders | 4 / 2 / 0 | 1536 / 768 / 0 | 0 / 2 / 4 | 1536 / 2304 / 2304 | 4992 / 5376 / 5376 |

The shared slot assembled one 768-byte float32 array and wrote 64 vertices each step. Every other case assembled two arrays totaling 1,536 bytes and wrote 128 vertices per step across its holders. The two-holder case staged one holder at a time, lowering its simultaneous buffer requirement.

## Step 5 comparison

The table above records the original measurements. Running the same fixture now gives the following physical fetch counts.

| Consumer layout | Phase 1 cold / pan / warm | Step 5 cold / pan / warm |
| --- | ---: | ---: |
| Same channel, two holders | 4 / 2 / 0 | 2 / 1 / 0 |
| Same channel, offset crops swapped | 3 / 2 / 0 | 3 / 0 / 0 |
| Different channels, same chunks | 2 / 1 / 0 | 2 / 1 / 0 |

After the pan, the worker retains three native blocks totaling 1,152 bytes for each case. Each holder still receives its own mutable samples. The [shared read tests](../../tests/test_shared_reads.py) also submit both holders in one transfer and check the values after one waiter cancels.

## Step 6 comparison

Two independent slots sampling the same channel now use **64 vertices** together for the two-block crop, down from 128. At step 6 they still assembled two private dense results. Swapping the offset views continues to require 128 vertices and zero additional fetches. The [delivery tests](../../tests/test_ram_delivery.py) verify that moving just the surface splits a 64-vertex range into two and that restoring its transform returns to 64 vertices without another read.

## Step 7 comparison

The two independent slots now share both the budget and a single 768-byte dense result when the sampling and normalization agree. The baseline verifies the same 2 / 1 / 0 cold, pan and warm physical fetch counts as a default volume and surface. The offset crops still use separate dense results and fetch 3 / 0 / 0 chunks. The [scripted budget test](../../tests/test_recipe_reload.py) verifies the same allocation when one input uses a path and the other uses an explicit model.

## Reproduce

From the repository root in the Blender test environment, run the focused fixture with output enabled.

```sh
python -m pytest -q -s tests/test_ram_baseline.py
```

[The fixture](../../tests/test_ram_baseline.py) creates an uncompressed OME-Zarr v2 pyramid with two channels. The fine array is 2 × 3 × 4 × 24 in CZYX order. Its three uint16 chunks are 2 × 3 × 4 × 8, or 384 bytes each. A full initial load establishes the holder and normalization scale. Restarting the reader empties worker caches while leaving that Blender view intact.

The test supplies deterministic frustums directly to the existing planner. The first request covers X indices 0–15. The pan covers 8–23. The final request returns to 0–15. In the offset case the second slot starts on the right, moves left and returns right. The test checks the actual Blender import sockets, reads the holder vertices at each offset and compares every normalized sample against a separate Zarr read in storage order.

Two additional checks exercise behavior outside the table.

- A 4,096-byte planning budget per channel selects the native 12 × 2 × 2 XYZ level with step 2. The test compares the result to level 1 read directly.
- A completed left crop waits for collection while the requested view changes to the right crop. Only the two right-crop deliveries reach Blender and the transfer buffer is released.

## Measurement boundaries

[The worker probe](../../tests/ram_reader_probe.py) runs only under the test launcher. It observes successful chunk payload fetches at the Zarr local store, including duplicate keys, and counts actual float32 block-cache hits. The fetch count excludes metadata, initial setup and independent reference reads. It measures requests to the backing store. Operating system page caching can still prevent device I/O.

Peak tracked bytes are the largest simultaneous payload total at transfer and packing boundaries. Count the worker’s live block caches and all measured holder position buffers, plus the shared transfer and detached arrays during delivery, or the dense results and XYZ staging array during packing. These cases replace all channel ranges. Exclusions include Python and Dask overhead, decoder scratch space, the two control bytes, Blender geometry outside the position arrays and unobserved short-lived allocations. Process RSS and total memory use require separate measurements.

The read counts describe the current local fixture and dependency versions. Keep the correctness checks when switching readers. Update the baseline expectations explicitly when a new sharing policy changes the observed work.
