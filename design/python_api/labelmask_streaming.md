# RAM labelmask validation

[Reader benchmark](labelmask_streaming.py) · [54 measurements](labelmask_streaming.csv) · [Pan measurements](labelmask_pan.csv) · [Original crop definitions](labelmask_zmesh.md)

## Remote Chromosomes

The EMBL Dino masks array has seven channels. Channel 1 is Chromosomes. Each physical chunk spans 64 channel slots, one Z plane and 64 × 64 pixels. Selecting one channel still reads the intersecting compressed chunks. The storage layout makes a full overview expensive even with small uint16 sample arrays.

| Full level | MiB for one channel | Physical chunks intersected |
| --- | ---: | ---: |
| s4 | 0.94 | 232 |
| s3 | 7.44 | 1,044 |
| s2 | 59.29 | 8,316 |
| s1 | 473.30 | 66,384 |
| s0 | 3,782.26 | 508,392 |

On this connection, 96 s2 chunks (Z 100–123, Y and X 128–255) took 5.50 s with synchronous Dask and 0.66 s with 16 workers. Both sample sums were 5,489,463. Full s2 read and assembly took 31.53 s in a separate parallel probe. A fresh standalone bpy import with dynamic sampling, automatic meshing, no viewport and a 64 MiB budget took 34.31 s including evaluation, with 224 labels and 269,610 faces. These are separate runs with network variability. Full s1 and s0 downloads were not attempted.

With one active channel and a 512 MiB budget the full s1 level fits. The budget limits selected native samples. It does not predict request count, decompression work or mesh density. The reader now uses the same bounded concurrency for grids and labels. Batch completion extends the 120 s timeout. A blocked batch or a native meshing call without progress can still time out.

## Dynamic viewport planning and holder storage

The local benchmark below predates packing the labels into the holder. A subsequent standalone test of the full cached s2 chromosomes (270,934 vertices, 269,610 faces) measured 0.12 ms for an unchanged refresh and 25.1 ms for forced Geometry Nodes evaluation, medians of seven calls. These exclude viewport drawing.

A separate CPU-only planning probe used the Dino chunk layout and a 64 MiB input budget. For a centered orthographic clip rotated about Y (cosine 0.8, half-width 680 native voxels), Dynamic selected 8,280 s2 blocks. Recursing to individual intersecting blocks took 239 ms. Testing plane bounds in bounded NumPy tiles took 1.6 ms. Static s2 went from 174 ms to 0.8 ms. A fully enclosed dataset already planned in less than 1 ms. Changing the selected blocks can still cause new reads and remeshing.

## Local reader and Blender

Each cell through load is a median in milliseconds across the six label channels, one cold process pair per channel. The last two columns give the largest increase in peak RSS over the corresponding process baseline, in MiB. The native level is the only one provided in each local case. The streaming budget rounds up to whole MiB. The s1 and s2 crops cover the same field of view.

| Region | Backend | Budget | Decode | Mesh | Transfer | Write | Evaluate | Load | Reader Δ | Blender Δ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| s4 overview | OpenVDB | 1 | 9.7 | 8.6 | 2.9 | 3.8 | 2.2 | 1052 | 43 | 26 |
| s4 overview | zmesh | 1 | 8.7 | 6.4 | 3.0 | 4.6 | 2.9 | 1037 | 28 | 27 |
| s3 overview | OpenVDB | 8 | 32.7 | 35.9 | 3.1 | 12.0 | 5.2 | 1111 | 97 | 71 |
| s3 overview | zmesh | 8 | 34.1 | 30.8 | 3.4 | 18.4 | 7.0 | 1122 | 82 | 102 |
| s2 crop | OpenVDB | 4 | 16.7 | 42.7 | 3.6 | 32.6 | 9.2 | 1142 | 111 | 133 |
| s2 crop | zmesh | 4 | 16.2 | 42.4 | 3.7 | 45.8 | 10.3 | 1132 | 120 | 160 |
| s1 crop | OpenVDB | 32 | 114.7 | 237.3 | 9.0 | 165.7 | 29.4 | 1584 | 528 | 592 |
| s1 crop | zmesh | 32 | 117.5 | 266.0 | 9.9 | 304.4 | 43.6 | 1791 | 465 | 859 |

- The worst main-thread writes were for the s1 nucleus crop. OpenVDB took 562 ms to write and 237 ms to re-evaluate. zmesh took 856 ms and 373 ms. With zmesh the Blender peak increased by 859 MiB, 827 MiB above the input budget. The reader increase was 465 MiB, 433 MiB above that budget. These are independent high-water marks. Do not add them or add the shared payload again. The worker unmaps the payload before Blender copies it, so each process's individual peak can already include the same pages.
- EM plus masks 1, 4 and 6 at s3 took 1.82 s with either backend. All six labels took 1.63 s with OpenVDB and 1.65 s with zmesh. Each consumer retained s3.
- Both meshers rejected the 96³ alternating checkerboard and used stride two. Sampling one parity leaves one ID. This is a lossy safety fallback. The generated two-level integration test checks native-level fallback instead.
- During 22 synthetic clip changes about 15 ms apart across the s1 chromosome crop, the longest interactive refresh took 13.0 ms with OpenVDB and 19.0 ms with zmesh. Both committed the last block at X 192–255. Settling after the loop took 20 and 26 ms respectively. The pan CSV includes the initial load in cumulative stage times. This exercises the timer path with a simulated projection, excluding viewport drawing.

## Method

Run in the standalone bpy environment with both backends installed. Use a disposable folder for the cached arrays and fresh output files. The first run downloads missing source crops.

```sh
python design/python_api/labelmask_streaming.py /tmp/dino results.csv
python design/python_api/labelmask_streaming.py /tmp/dino pan.csv --pan
```

Local compressed Zarr copies use CZYX blocks of 1 × 32 × 64 × 64. Timers wrap the real reader process and Blender helper construction. Decode includes cache lookup, decompression and assembly. Mesh includes safety and preparation plus the two native stages. The CSV separates OpenVDB mask insertion or zmesh indexing (native_ms) from polygon extraction or per-ID retrieval (extract_ms). OpenVDB runs surface generation inside extraction. Transfer covers the mesh offer through detached host arrays. Write covers bulk mesh construction. Evaluation forces a fresh dependency graph update after load. Load includes worker startup and graph creation, excluding that final evaluation. Stage timings overlap the load and should not be summed. Measurements were collected on macOS with standalone bpy. Single runs are sensitive to machine load.

## Remote reader comparison

[Benchmark](labelmask_remote.py) · [Dino rechunking utility](rechunk_dino.py)

The same s2 chromosome region (Z 80–175, Y and X 128–255, 384 source chunks) was read three times per configuration in shuffled order. Each Dask read used a fresh block cache. Every result matched the cached original exactly. These are elapsed read times, excluding metadata, meshing and Blender. Connections and server caches may be warm.

| Method | Concurrency | Crop median (s) | Full s2 (s) |
| --- | ---: | ---: | ---: |
| Current Dask block reader | 16 | 1.82 | 31.43 |
| Dask block reader | 32 | 1.16 | 23.49 |
| Direct Zarr selection | 10 | 1.82 | |
| Direct Zarr selection | 16 | 1.27 | |
| Direct Zarr selection | 32 | 0.90 | |
| Direct Zarr in 32-plane slabs | 32 | 0.90 | 12.96, 13.29 |

Direct reads used Zarr's async concurrency setting and a dense box. On s4 and s3, separate direct reads at concurrency 32 took 0.46 and 1.68 seconds respectively. Showing s4 while loading s2 looks promising. Each overview adds work. Limit any direct path to dense cache misses and bound both slab size and in-flight work to preserve cancellation and avoid reading culled blocks. Keep the existing path for sparse selections and cache hits.

A temporary local copy containing all seven channels at s2–s4 took 20.59 seconds to write and verify. With CZYX chunks of (1, 32, 64, 64) the existing local Dask path read s2 Chromosomes in 0.265 seconds (288 chunks). The local comparison also changes storage medium and compressor. A full s0–s4 conversion was not run.

Run the benchmark from the repository root with `python design/python_api/labelmask_remote.py` or add `--full`. Supply a cached XYZ array as a positional argument to verify against an independent reference. Otherwise the first run supplies the comparison values.
