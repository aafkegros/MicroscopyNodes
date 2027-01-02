# Remaining work after the Python API and RAM refactor

Start with the three scene examples. They exercise the public API without changing the dataset workflow and give the documentation review something concrete to work from. The first dependency for merging without `design/` is deciding which examples should survive.

Blender owns the scene, import settings and timeline. Keep the dataset-oriented GUI, the single shared streaming budget and the two resolution modes. Use focused tests for each change. Keep the handwritten guide, decisions about examples, publication and release under maintainer control.

## 1. Build three small scene examples

**Drafts ready for review.** [Axes](examples/axes.py), [time and scale bar](examples/annotations.py) and [slice cube](examples/slice_cube.py) each generate a calibrated synthetic dataset. Run them in separate empty scenes. Focused standalone Blender checks verified the evaluated grid spacing and material, elapsed-time renders, physical bar length at two zooms and slice geometry at five frames. Review them in the Scripting workspace before choosing which scripts to publish.

| Script | What to demonstrate | How to check it |
| --- | --- | --- |
| Axes | Find `ds.axes`, handle missing axes, change tick spacing and appearance through the live modifier and material. Use [Axes](../../microscopynodes/objects/axes.py) to identify the controls. | Use anisotropic voxels and a transformed holder. Confirm the labels and spacing still match physical coordinates. |
| Time and scale bar | Build a camera annotation using [TimeAnnotation and the scale bar groups](../../microscopynodes/nodes/geometry/annotation/). Supply a known acquisition interval. Explain when to use a rigid or dynamic bar. | Check two source timepoints and two camera framings. Verify the elapsed time against the source index and the bar against a known distance. Distinguish acquisition time from playback FPS. |
| Slice cube | Extend the idea in [masking.py](examples/masking.py) with keyframes on `ds.slicecube.object`. Derive travel from the dataset bounds. Show the difference between clipping the display and enabling RAM slice culling. | Inspect the first, middle and last frames. Confirm the intended plane moves through the specimen and the holder stays fixed. |

Prefer ordinary bpy and nodebpy calls. Record awkward access or missing public hooks before adding any new API. Review the rendered result with the maintainer before promoting a script.

## 2. Make standalone installation reproducible

**Investigate first.** Coordinate with the maintainer’s installation work before changing distribution metadata or writing installation instructions. This is where the omitted installation step from [typing and discoverability](typing_discoverability.md) belongs.

1. Audit [pyproject.toml](../../pyproject.toml), [build.py](../../build.py) and the [extension manifest](../../microscopynodes/blender_manifest.toml). The current Poetry environment pins Python 3.13.13 and bpy 5.2.0. Establish which Python and bpy combinations actually work and how OpenVDB is found in the main and child processes.
2. Build a local wheel and inspect its contents. Check `py.typed`, node assets, reader and export workers, and whether bundled extension wheels or development files leak into the package. Decide how standalone dependencies should be supplied without changing Blender’s extension installation.
3. Install the wheel in a clean environment outside the checkout. Exercise the supported registration path, create a dataset, stream a local pyramid, mesh labels, write a file cache, save a blend and reopen it in a second process. Verify editor completion against the installed package.
4. Record verified platforms, unsupported combinations and exact commands for later guide work. Test the extension ZIP separately on supported Blender versions.

**Done when** a standalone user can reproduce the save and reopen example without repository paths, development registration helpers or manual edits to site-packages. Publishing to PyPI is a separate decision.

## 3. Review documentation together

**Maintainer-led.** Wait for the first manual guide pass and example choices. Work side by side on one page and its examples at a time.

- Inventory the existing scripts, including the three remote datasets. Mark each keep, rewrite, test only or drop. Start with opening a dataset, then channel settings, graph construction, shaders, measurements and animation. Verify any external files required by each download.
- Check the guide against the generated reference and current examples. In particular, [running scripts](../../docs/python_running.md), [data](../../docs/python_data.md) and [objects](../../docs/python_objects.md) still mention removed calls such as `micn.open`, `micn.load` or `ds.import_channels`. Check RAM labelmasks, saved geometry versus restarting the reader, normalization, and the two resolution modes.
- Compare the icon work with the current site before porting it. The remote-tracking branch available locally is `origin/docs-icon-split` (singular). Review the macro, assets and theme changes separately so current prose survives.
- **Independent investigation** — inspect how nodebpy uses Tree Clipper WebRender. Prototype one import node with dynamic controls, one shader group and one complete tree in isolation. Check socket accuracy, readability, dark and light themes, offline assets, licensing and whether generation needs Blender. Keep the existing text and socket tables accessible. Agree on the result before rolling it out across nodes and trees.

### Before removing design/

The docs still consume this directory. [docs_macros.py](../../docs_macros.py) generates downloads from it. [Examples](../../docs/python_examples.md), [geometry](../../docs/python_geometry.md) and [shaders](../../docs/python_shaders.md) include scripts directly.

1. Move only approved scripts and companion data to a durable location. Update snippet paths and the download hook together. Keep a single source for the displayed and downloaded script.
2. Keep the independent test fixtures under `tests/examples/`. Check the repository for remaining build, guide and test references to `design/`.
3. In a temporary checkout without `design/`, run a strict MkDocs build and the focused example and reference checks. Open representative downloads and verify the HTML, Markdown reference, images and links. Review any remaining decisions in this plan for transfer to a durable issue list before the directory is stripped.

## 4. Validate the integrated workflow

**Before merge.** Exercise the installed extension in Blender’s GUI. Existing automated checks and simulated navigation cover much of the logic. Focus manual review on what users see.

- Load a volume and labelmask together. Compare the panel and both node types during initial load, refinement, a pan, a timepoint change and a failed read. Check narrow layouts, physical units, visible and requested timepoints, and final status under both resolution modes.
- Select a dataset child, change a single import, reload settings, save, reopen offline and restart the reader. Confirm the selected holder, custom links, shader edits and packed geometry behave as intended. Check the online-access prompt with networking disabled.
- Try a constrained machine or slow network with a small streaming budget. Record time to first useful view, dropped interaction, reader and host memory, and recovery after cancellation. The budget limits native input samples. Temporary decoding, meshes and Blender geometry can exceed it. Use [remote reads](virtual_rechunk.md) and [labelmask measurements](labelmask_streaming.md) as baselines. Only expand the backend or platform matrix to investigate a specific discrepancy.

Record the Blender build, platform, dataset, settings and reproduction steps for failures. Fix reproducible regressions separately.

## 5. Investigate later

| Priority | Question | First useful result |
| --- | --- | --- |
| First research topic | How should scripts access scientific data? | Specify original lazy data, selected native level, resident crop and evaluated grid separately. Test signed values, normalization, time, region, affine, units and missing sources. Decide whether import-node methods are warranted. |
| After data semantics | Can scripts measure projected intensity per object? | Extend [evaluated.py](examples/evaluated.py) with known IDs and a hand-checkable mean. Define the sampling and weighting. Reuse NumPy and Blender where possible. |
| As examples need it | Is dataset discovery still awkward after automatic reload selection? | Compare current holder lookup with a possible `Dataset.from_active()` or scene view. Check child selection, multiple scenes and ambiguous names before expanding the API. |
| With representative inputs | Which [advanced workflows](workflows.md) need further work? | Verify MRC and Molecular Nodes registration, RGB and signed ranges across levels, and track coordinates. Keep mesh-to-SAM integration exploratory. |

## Explicitly deferred

- **Animation playback scheduling.** Keep current latest-request behavior. [Playback measurements](progressive_loading.md#playback-limit) reproduce starvation. If revisited, compare finishing one in-flight preview and skipping ahead with cancellation. Preserve accurate scrubbing and synchronous renders.
- **Dataset-wide GUI changes.** Revisit after real-world use, roughly a year after rollout. Collect concrete reload and custom-graph problems first. Keep current dataset management intact.
- **Lookup benchmarking and general graph repair.** Reopen only for a demonstrated bottleneck or a specific failing workflow.

## Already covered

The [API implementation](implementation.md), [custom imports](import_node.md), [RAM rewrite](ram_rewrite.md), [RAM labelmask implementation](ram_labelmask.md) and [progressive loading](progressive_loading.md) are implemented. Some earlier design notes describe intermediate states. In particular, RAM labelmasks are enabled and individual RAM budgets were deliberately dropped.

The normalization flag, automatic reload-holder selection, manifest permission review, online-access prompt, channel-aware shader operators, folder reorganization and generated Markdown reference are also in place. Include them in relevant checks without scheduling another rewrite.
