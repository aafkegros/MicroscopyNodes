# Virtual rechunking for Dino RAM reads

[Benchmark script](virtual_rechunk.py) · [Full overview](virtual_full.csv) · [Pan sequence](virtual_pan.csv) · [Eight-plane follow-up](virtual_short.csv)

## Findings

For this dataset, **eight-plane virtual blocks and a shared cap of 32 remote reads** are a good candidate for an interactive prototype. The 32-plane blocks were faster for a full overview and comparable to direct Zarr at the same cap. Eight planes gave shorter waits when crossing block boundaries and less overfetch in the pan sequence. These measurements do not establish an optimal setting for other datasets. A runtime trial should also measure cancellation, memory use, mesh cost for enlarged crops and how often the larger boxes cause Dynamic to select a coarser scale.

## Full s2 overview

Seconds for one cold read per case, excluding metadata. All cases issued 8,316 physical chunk gets. The logical task counts were 8,316 for current, 1,044 for eight planes and 288 for 32 planes. Direct Zarr used eight slab selections.

| Method | Cap | Volume | Chromosomes |
| --- | ---: | ---: | ---: |
| Current | 16 | 34.62 | 33.56 |
| Current | 32 | 24.19 | 24.67 |
| Virtual 8 | 16 | 26.19 | 37.56 with retries, 24.21 on repeat |
| Virtual 8 | 32 | 14.75 | 15.81 |
| Virtual 32 | 16 | 25.16 | 23.13 |
| Virtual 32 | 32 | 13.13 | 13.25 |
| Direct | 16 | 25.53 | 26.00 |
| Direct | 32 | 13.60 | 13.77 |

An earlier full comparison was interrupted when the volume run with native blocks and 32 workers stopped progressing. The completed full comparison used a benchmark-only 10-second timeout per store get with up to two retries. The eight-plane label case at cap 16 retried 13 requests. An [isolated repeat](virtual_repeat.csv) completed without retries. The CSV counts original gets and retries separately. The initial four-pan experiment predates the timeout guard.

## Scope

The benchmark reads [Dino masks](https://s3.embl.de/microscopynodes/FIBSEM_dino_masks.zarr/.zattrs) at s2. Channel 0 is the intensity volume and channel 1 is Chromosomes. Both channels are in the same seven-channel physical chunks, nominally 64 × 1 × 64 × 64 in CZYX order. The sample layout is identical for the two products. Volume output is a Fortran-order float32 XYZ array. Labels retain their original uint16 dtype and byte order. Every strategy must return exactly the same samples in the requested region.

Timing starts with an open array and includes allocating and assembling the output. It excludes pyramid discovery, projection, worker startup, process transfer, normalization, meshing, Blender and viewport drawing. The decoded cache is empty for each initial read. Server caches and HTTP connections may be warm. The six cases run serially in shuffled order. Network variability limits precision.

## Methods

- **Current** uses the existing `Plan`, `read_plans` and `BlockCache` with the native spatial chunks. The production remote reader uses 16 workers. The 32-worker run isolates the effect of concurrency.
- **Virtual** passes larger logical CZYX chunks to `da.from_zarr` when opening the array. Each task reads all seven channels and 32 adjacent Z planes. There is no physical rewrite or post-read Dask rechunk graph. The follow-up groups eight planes instead. The benchmark rounds out to the logical block boundary and trims to the requested ROI for comparison.
- **Direct** reads the selected channel in dense Zarr slices up to 32 planes thick. During a pan it copies the overlap from the previous output and reads only the new strip. This prototype assumes a single-axis translation and a reusable output array. It has no history beyond the last view and no shared multichannel cache. Its timings describe a possible implementation, not a drop-in replacement for sparse or multi-consumer reads.

A semaphore on the Zarr store caps outstanding chunk gets across the entire benchmark case. More Dask threads can otherwise multiply the parallelism of Zarr's nested async reads. CSV `gets` counts store calls, `peak` counts simultaneous calls inside the cap, and `blocks` counts selected Dask blocks (including hits) or direct slices. The Dask budget is 64 MiB with a separate 16 MiB decoded block cache, as for a single active stream. Each physical chunk contributes 56 KiB of decoded seven-channel data to that cache.

## Pan sequence

The initial box is 128 × 128 × 64 XYZ samples starting at (128, 128, 64). Move 64 samples along X, eight along Z, then undo the Z move followed by the X move. Each step completes before the next starts. This measures the cost to obtain the next view without simulating a continuous drag, cancellations or viewport redraw. The small Z step is deliberately unaligned for 32-plane blocks.

The table gives median elapsed seconds over three runs. Pan time is the median of each run's four-step total. The eight-plane cases ran separately alongside a repeat of the current 16-worker control (1.20 s for volume pans and 1.14 s for labels).

| Logical depth | Read cap | Volume initial | Label initial | Volume pans | Label pans | Chunk gets across four pans |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 (current) | 16 | 1.094 | 1.022 | 1.208 | 1.203 | 284 |
| 1 | 32 | 0.744 | 0.787 | 0.833 | 0.879 | 284 |
| 32 | 16 | 0.808 | 0.845 | 1.582 | 1.537 | 480 |
| 32 | 32 | 0.499 | 0.452 | 0.945 | 0.943 | 480 |
| 8 | 16 | 0.797 | 0.770 | 0.927 | 0.924 | 288 |
| 8 | 32 | 0.443 | 0.438 | 0.576 | 0.573 | 288 |
| Direct | 16 | 0.868 | 0.833 | 1.084 | 1.103 | 320 |
| Direct | 32 | 0.513 | 0.514 | 0.681 | 0.684 | 320 |

The initial selection touches 256 physical chunks for every strategy. One-plane, eight-plane and 32-plane layouts issue 256, 32 and 8 Dask tasks respectively. A Z shift by eight planes requires 32 fresh chunks with the first two layouts. With 32-plane blocks, it requires 128. The rounded box then needs 21 MiB of decoded seven-channel blocks, exceeding the 16 MiB LRU. Returning to the previous Z position takes another 96 gets, compared with zero for the other Dask layouts.

## Fine movements

[Two runs](virtual_fine.csv) moved the same starting box nine times by one Z plane. The table shows the mean of the two totals for the nine moves, excluding the initial load. While a request stays inside the same rounded Dask box, the benchmark reuses the previously delivered samples and trims them for verification.

| Method | Cap | Volume (s) | Chromosomes (s) | Gets | Steps with reads |
| --- | ---: | ---: | ---: | ---: | ---: |
| Current | 16 | 0.530 | 0.539 | 36 | 9 |
| Current | 32 | 0.524 | 0.539 | 36 | 9 |
| Virtual 8 | 32 | 0.160 | 0.170 | 64 | 2 |
| Virtual 32 | 32 | 0.250 | 0.278 | 128 | 1 |
| Direct | 32 | 0.414 | 0.427 | 36 | 9 |

The eight-plane layout incurred roughly 77–90 ms per boundary crossing. With 32 planes the first step took about 247–276 ms. Nine steps are a short, alignment-dependent trace. The numbers describe reader latency and do not measure main-thread stalls.

## Reproduction

Run from the repository root in an environment with the extension's reader dependencies. These measurements used Python 3.13.13, Dask 2026.11.0, Zarr 3.4.2 and NumPy 2.3.4. Each command reads remote data without modifying the source.

```sh
python design/python_api/virtual_rechunk.py > virtual_pan.csv
python design/python_api/virtual_rechunk.py --full --rounds 1 > virtual_full.csv
python design/python_api/virtual_rechunk.py --short-blocks > virtual_short.csv
python design/python_api/virtual_rechunk.py --full --rounds 1 --product labels --only virtual8:16 > virtual_repeat.csv
python design/python_api/virtual_rechunk.py --fine-pan --rounds 2 > virtual_fine.csv
```

## Runtime follow-up

The reader now grows thin spatial axes for remote unsharded Zarr arrays even below the original task-count threshold. Each extra doubling requires the axis to be at most a quarter of the longest spatial block edge before growth. This additional grouping stops at eight source chunks or 512 KiB of decoded logical data, counting all channels and frames in the block. The pre-existing large-array task reduction can still produce larger blocks. Local and sharded arrays retain the original layout policy.

The remote worker limit and shared Zarr request cap use four slots per available logical CPU, up to 32. The semaphore covers all requests on the reader's Zarr loop. A queued request gets its ten-second timeout only after acquiring a slot. Transient failures get up to two retries with backoff. The streaming budget still measures selected native inputs and does not include temporary decoder memory, the decoded block cache or Blender geometry.

Standalone bpy, one active channel and a 64 MiB input budget selected full s2 for both live checks. Each used 1,044 Dask blocks of at most 7 × 8 × 64 × 64 samples. The intensity volume completed in 16.54 seconds and Chromosomes in 16.32 seconds (224 labels, 269,610 faces). These include dataset construction and a view-layer update. Network times vary. Lower CPU limits were tested by simulating available CPU counts, without profiling low-memory hardware.
