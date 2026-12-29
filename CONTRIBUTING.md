# Working on Microscopy Nodes

The extension lives in [microscopynodes/](microscopynodes/). Blender owns the live scene. A `DatasetModel` describes what to import. A `Dataset` wraps a holder in Blender and reads its objects, channels and sources from the current graphs.

## Follow an import

1. Python callers start in [dataset.py](microscopynodes/dataset.py) or [api.py](microscopynodes/api.py). The GUI reads panel settings in [ui/settings.py](microscopynodes/ui/settings.py) and runs modal or background imports in [ui/operators.py](microscopynodes/ui/operators.py).
2. Both paths use [importing/pipeline.py](microscopynodes/importing/pipeline.py). Preparation opens data or generates missing files. Applying the job binds its results to Blender objects on the main thread.
3. [importing/recipes.py](microscopynodes/importing/recipes.py) builds the default graphs. [importing/reload.py](microscopynodes/importing/reload.py) follows live links to distinguish those graphs from independent scripted imports. Single-node changes go through [importing/node_updates.py](microscopynodes/importing/node_updates.py).

## Where changes belong

| Area | Responsibility |
| --- | --- |
| `api.py`, `dataset.py`, `scene.py`, `recipes.py` | Public exports, live dataset and scene access, and scripting recipes |
| `models/` | Configuration, validation, units and shared argument types |
| `objects/`, `materials/` | Live object, channel, input, source and shader wrappers |
| `nodes/geometry/`, `nodes/shader/` | Typed node groups, sockets and graph builders |
| `blender/`, `ui/` | Shared Blender operations, panel properties, menus and operators |
| `io/` | Format readers, lazy arrays, metadata and file cache generation |
| `streaming/` | RAM requests, shared budget, reader lifetime and packed samples |

Use package-relative imports so the same code loads under `microscopynodes` and Blender's `bl_ext` prefix. Two workers start by filename. [The RAM reader](microscopynodes/streaming/reader_worker.py) runs in isolated Python without Blender. [The cache worker](microscopynodes/io/cache/worker.py) runs in background Blender and receives the extension package name.

## Check a change

Run the relevant checks from the repository root in the project environment.

- Print direct dependencies with `python tests/test_import_boundaries.py`. Check module moves with `python -m pytest tests/test_import_boundaries.py`.
- For public signatures and node sockets, run `python tests/typing/check_contract.py` and see the [typing checks](tests/typing/README.md). The [public API tests](tests/test_public_api.py) also check generated reference pages.
- For import changes, compare GUI and Python behavior in [test_import_pipeline.py](tests/test_import_pipeline.py). For saved data, check [test_saved_streams.py](tests/test_saved_streams.py). Reopening a scene must preserve packed samples without starting a reader.
- Keep executable regression scenarios in [tests/examples/](tests/examples/). The documentation can evolve independently of those fixtures.
