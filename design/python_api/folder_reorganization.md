# Folder reorganization

Reorganize the extension before generating the consolidated Markdown reference in [discoverability step 8](typing_discoverability.md). Make one independently testable move at a time. This plan is temporary. The repository will drop `design/` before merge. Keep lasting tests, code, examples and build inputs outside it.

## Contracts to preserve

- The public imports, exported names, signatures, nodebpy socket types and interactive listings stay stable. Preserve both `import microscopynodes as micn` and Blender’s extension prefix, including `micn.recipes`, `micn.nodes.geometry` and `micn.nodes.shader`.
- Keep the dataset-based GUI, its panel settings, background and modal operators, progress, cancellation, reload selection and settings-only updates. Keep the same construction helpers available to scripts. Independent scripted imports remain independent of GUI reloads.
- Blender owns the holder, modifier names, bundle links, channel controls, materials, import settings and packed samples. Keep registered class IDs, node group names, socket identifiers, custom property keys and saved-scene associations stable. Opening a scene must not start a reader.
- Keep import requests, jobs, reader handles and editing sessions temporary. Preserve a shared RAM budget and the existing file export and reader protocols.
- Leave the handwritten guide to its author. Separate moves from behavioral changes. Update imports, mocks, worker launch paths, reference tooling and affected tests in the same pass as each move.

## 1. Inventory and boundaries

Implemented. Run `python tests/test_import_boundaries.py` from the repository root with Python 3.13 to print direct package dependencies without starting Blender. The [boundary tests](../../tests/test_import_boundaries.py) also check that runtime imports support a variable extension prefix, that the package does not import test or design code, and that data modules have no direct imports of Blender, the UI or graph wrappers. Update the protected paths when moving modules.

The inventory includes imports inside functions. It skips `TYPE_CHECKING` branches and does not infer transitive dependencies, dynamically assembled import names or registration side effects. An edge in both directions can be a pair of deferred imports. Check the call sites before changing initialization order.

### Dependencies at the start of pass 1 and intended ownership

| Current code | Dependencies that affect a move | Destination |
| --- | --- | --- |
| `api/api.py`, `api/adapters.py` | Convenience calls use `Dataset`. The adapters build source models, interpret calibration and apply display defaults. Models also call the adapters. | `api.py` and helpers in `models/source.py` and `models/dataset.py` |
| `data_model.py` | Public models share aliases and bounds with preparation models. File factories read preferences, reader options and cache artifacts. | `models/` for public configuration, `importing/` for job data |
| `file_to_array/` | `__init__` loads GUI callbacks and registers `ArrayOption`. Format loaders use local imports of `SourceLevel` when reading metadata. | `io/readers/` and `io/arrays.py`, GUI pieces in `ui/` |
| `io/` | Cache generation uses Blender paths, progress and array helpers. The read planner and standalone reader have different startup requirements. | `io/cache/` and `streaming/` |
| `blender_state/` | Dataset and scene wrappers, import orchestration, live source lookup and streaming share a package. Several functions read add-on preferences. | `dataset.py`, `scene.py`, `importing/`, `objects/` and `streaming/` |
| `blender_objects/` | Wrappers reference the dataset and node builders. Editing invokes import preparation. Branches access shader nodes and colormaps. | `objects/`, `materials/` and `importing/` |
| `recipes.py`, `blender_objects/recipes.py` | Public recipes wire graphs during an edit. Internal helpers also recognize GUI-owned paths and apply reloads. | Keep `microscopynodes.recipes` importable. Separate shared construction from reload handling in `importing/`. |
| `handle_blender_structs/` | Mixes NumPy helpers, scene callbacks, modifier access, units, keyframes, progress and collections. | Distribute by responsibility. Reserve `blender/` for shared Blender operations. |
| `nodes/` | Node groups have public package exports. The custom import node invokes UI actions and bound wrappers delegate to node updates. | Keep the public node namespaces. Keep the UI bridge local to the custom node. |
| `ui/` | Operators and controls call the import pipeline. Preferences derive the add-on key from the package name. | Keep registration and panel interaction in `ui/`. |

### Target layout

```text
microscopynodes/
    __init__.py          public exports and Blender registration
    recipes.py           public recipe entry points
    api.py               public exports, add_image and add_labels
    dataset.py           live dataset and object mapping
    scene.py             scene wrapper and render settings
    models/              source, channel, dataset, scene, shader, names, types, units
    objects/             holder, multichannel, channels, inputs, sources, editing, axes, slice_cube
    materials/           branches, editing, colormap, slicing
    importing/           pipeline, preparation, node_updates, recipes, reload, progress
    io/                  arrays, metadata, rescaling, histogram
        readers/         format loaders and chunk helpers
        cache/           artifacts, volume, labelmask, generation, process and worker
    streaming/           grid_requests, dataset, multiscale, packing, viewport, handlers, reader_process, reader_worker
    nodes/
        geometry/
        shader/
    blender/             keyframes, modifiers, layout, constants, scene_scale
    ui/                  panel, properties, settings, preferences, operators, channels, array_options, file_selection, node_menus
```

Keep the public recipe module at the package root so that both attribute access and explicit submodule imports work. The names above describe ownership. Small related functions can stay together.

### Dependency direction

1. Public entry points and the GUI call shared orchestration. Neither needs to construct the other’s interface. Pass preferences to reader functions at the boundary. Keep Blender callbacks out of format readers.
2. Model validation, calibration math and format metadata can run without opening a scene. Keep array indexing and numeric unit conversion independent of Blender. Today the file factories still reach into `ui.preferences`. Move that lookup only when its defaults can be preserved.
3. Preparation consumes configuration and produces data products. Blender binding resolves the current graph and applies results on the main thread. Dataset reload and single-node updates remain distinct operations.
4. Object and material wrappers read Blender state and use node builders. Keep reusable group definitions independent of GUI selection. Avoid importing the entire extension from nested modules.
5. The standalone reader must start without importing Blender or executing the extension initializer. File exports can use background Blender. Test both processes independently.

### Path-sensitive entry points

- `streaming/reader_process.py` finds `reader_worker.py` beside itself. The worker starts under isolated Python, adds its `streaming/` directory and the adjacent `io/` directory to its search path and imports `multiscale` and `readers` directly. Move the worker bootstrap with its targets. Avoid a top-level `import io` for the new package because Python already provides `io`.
- `io/cache/process.py` locates `worker.py` by filename. The worker resolves `importing.preparation.ImportBatch`, `io.cache.generate`, `io.cache.artifacts` and `importing.progress` under the supplied package prefix. `importing/pipeline.py` computes that prefix. Change the dynamic imports alongside each move.
- `ui/preferences.py` derives the extension key from `__package__`. The package initializer delegates scene and window manager properties to `ui.properties.register_scene_props()` after registering the UI classes and custom volume node. Check unregister and re-register after any ownership change.
- `docs_reference.py` reads exported objects through Griffe and looks for `_import_access.py` beside import groups. `docs_fields.py` handles model fields. The typing contract checker currently opens source paths directly. Check these consumers whenever moving their inputs.

## 2. Models and shared types

Implemented. The [models package](../../microscopynodes/models/) owns the public source, channel, dataset, scene and shader configurations. Shared type aliases live in `models/types.py` and channel naming rules in `models/names.py`. Public imports remain available at the package root. The internal `data_model.py` module was removed.

[Preparation](../../microscopynodes/importing/preparation.py) owns `SourceImport` and `ImportBatch`. The generic dataset base shares physical bounds and validation between configurations and jobs through their `data` property. It has no import dependency on job types. The local file worker resolves preparation through its supplied extension prefix.

Compared validation and serialization schemas for the five public Pydantic models and two preparation models before and after the move. Checked GUI and Python parity, settings-only updates, lazy calibration, import defaults, file-worker JSON, the extension prefix, public types and generated reference fields.

## 3. Readers and cache

Implemented. [Readers](../../microscopynodes/io/readers/) handle format detection and file access. `io/metadata.py`, `io/arrays.py` and `io/rescaling.py` handle source options, lazy arrays, frame indexing and rescaling. [Cache generation](../../microscopynodes/io/cache/) owns file products, volume and label export, and the background Blender worker. Pass 4 relocates the standalone RAM worker.

`ui/file_selection.py` owns file callbacks and `ui/array_options.py` owns the array selector and its property group. Pass 6 consolidates both scene collections in `ui/properties.py` in their original order. Removed `file_to_array/` and `handle_blender_structs/array_handling.py`.

Checked metadata, GUI selection and reload, Python parity, cache paths and exports, cancellation, both worker entry points, public signatures and namespace listings. Verified a JSON cache job and two registration cycles under Blender's extension prefix.

## 4. Streaming

Implemented. [Streaming](../../microscopynodes/streaming/) owns the session-only dataset and channel streams, grid request collection, multiscale planning, reader pool and worker. `handlers.py` manages the shared budget, scene refresh and reader lifecycle. `viewport.py` computes one projection per refresh. `packing.py` handles live and offline ranges in the holder mesh. Blender remains authoritative for import bindings and packed samples.

The isolated worker imports `multiscale` and `readers` without executing the extension initializer. `grid_requests.py` avoids shadowing the third-party `requests` package on that worker’s search path. RAM and file exports share [volume histogram calculations](../../microscopynodes/io/histogram.py).

Checked request visibility, shared projection and budgets, cross-holder reads, delivery, packing, offline reopen, explicit restart, GUI import parity and public signatures.

## 5. Objects and materials

Implemented. [Objects](../../microscopynodes/objects/) owns live wrappers and source lookup. [Materials](../../microscopynodes/materials/) owns shader branches, editing, colormaps and slice shader links. [Blender helpers](../../microscopynodes/blender/) cover collection access, keyframes, modifiers, node layout, constants and scene scale updates. Numeric conversions and scale choices live in `models/units.py`.

Moved the internal recipe module intact to `importing/recipes.py`. Pass 6 separates reload associations from recipe construction. Public `microscopynodes.recipes` and the root wrapper exports keep their existing paths.

Checked live mappings, stale references, modifier animation, mixed channels, shader edits, reloads, GUI parity, runtime annotations and the Blender extension prefix. Generated reference assertions passed using a temporary non-strict build. A missing `python_geometry.md` link in the handwritten guide blocks strict builds.

## 6. Importing and GUI

Implemented. [Importing](../../microscopynodes/importing/) owns dataset jobs, single-node updates, data preparation and progress reporting. `reload.py` validates holders and follows live bundle connections to distinguish default recipe channels from independent imports. `recipes.py` builds and updates default graphs. Both GUI and Python imports use `pipeline.py`.

[UI](../../microscopynodes/ui/) owns panel settings, callbacks, channel controls and operators. `settings.py` reads the selected holder and translates panel input into models. `properties.py` registers scene and window manager properties in their original order. `operators.py` runs the modal and background workflows. Removed the last `handle_blender_structs/` modules.

Verified GUI and direct import parity, settings-only updates, independent graphs, cancellation, progress reporting and the extension-prefixed worker. Compared all 31 property definitions and their order, and exercised two registration cycles.

## 7. Public entry points

Implemented with root-level modules. [api.py](../../microscopynodes/api.py) defines `add_image`, `add_labels` and the names re-exported by the package root. [dataset.py](../../microscopynodes/dataset.py) and [scene.py](../../microscopynodes/scene.py) own the live wrappers. `micn.api` remains importable, and `micn.recipes` remains a separate module. Removed the old `api/` and `blender_state/` packages.

Source selection and calibration live in `models/source.py`. Per-channel visualization overrides live in `models/dataset.py`. Only the package root imports `api.py`. Internal callers use the defining modules.

Verified public help, completion, export identity, GUI parity, both import prefixes, mypy, Pyright and generated reference assertions. Used a temporary non-strict documentation build because the guide still links to the missing `python_geometry.md`.

## 8. Test assets

Implemented. The [regression scenarios](../../tests/examples/) and CSV fixtures are independent copies of the original API examples. Pytest and the [installed-extension check](../../tests/check_installed.py) read these copies. [Typing checks](../../tests/typing/README.md) cover the package source and test stubs. The [reference test build](../../tests/build_reference.py) uses the project’s MkDocs configuration and strict validation for generated pages only.

Verified representative Blender scenarios, generated references, mypy and Pyright in a temporary tree without `design/`. The guide author can revise the original scripts in `design/python_api/examples/` independently. The documentation site continues to use those drafts.

## 9. Verify the layout

Complete. The [contributor overview](../../CONTRIBUTING.md) records package responsibilities and the two worker entry points. The audit found no remaining forwarding modules to retire. Removed the unused internal collection helpers and added a check for missing relative import paths, including deferred and type-only imports.

Built the three platform archives with Blender 5.2.6 and compared their contents with the source tree and platform manifests. Installed the macOS ARM64 archive in a disposable profile, registered the extension twice with an intervening disable, then saved and reopened a packed volume without starting a reader. Linux and Windows received archive checks only.

Targeted checks passed for import boundaries, GUI and Python parity, worker startup, saved scenes, public signatures, completion and the strict generated API reference. All nine passes are complete.

## Before removing design/

Once the guide author has selected the examples to keep, move the reviewed scripts and any required assets to a documentation-owned location. Update `docs_macros.py` and the remaining snippet directives together, or remove references to discarded examples. Verify the retained downloads and snippets without `design/` at that point. This documentation check is separate from pass 8. No archive or migration of the design plans is needed.
