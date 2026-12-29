# Typing and API discoverability

Follow-up to the [public API cleanup](public_api_cleanup.md). A script author should be able to follow a dataset into its objects, imports, channels and shader branches through completion and inline help. Blender owns the live scene. The dataset-oriented GUI workflow stays intact.

Use the runtime annotations, docstrings and `__all__` exports as the shared source for interactive help and the generated reference. Keep the handwritten guide separate. The original step 6 on installation and editor setup is excluded.

## 1. Complete public member documentation

Implemented.

Document properties and methods on exported classes and their inherited Microscopy Nodes interfaces. Include the shader edit handles and typed import nodes returned by public calls. Give units, valid ranges, optional results and edit timing where they affect usage. Distinguish source inclusion from shader visibility and detached configurations from live branches.

Check public member docstrings at runtime and verify representative descriptions in the generated reference. Keep descriptions of Pydantic fields on the fields themselves.

## 2. Introduce the package and public namespaces

Implemented.

Give `help(micn)` a short overview of creating and reopening datasets. Explain how `micn.recipes`, `micn.nodes.geometry` and `micn.nodes.shader` fit into an edit. Reuse those summaries in the generated reference. Preserve public names and signatures.

Check module help, exported names and the rendered namespace pages.

## 3. Audit finite choices

Implemented. The 13 menu inputs on exported groups accept their Blender labels or a link. Shader math operations follow Blender’s Math node. Label-only imports offer file storage, while grid imports also offer RAM. Scene placement accepts the Blender presets or an XYZ tuple. Paths, names, data units and custom palettes stay open.

Check the live Blender menus and scene enums alongside the positive and negative calls in [check_types.py](../../tests/typing/check_types.py). The generated reference includes named menu choices alongside the group signatures.

## 4. Improve recipe overloads

Implemented. Each of `volume`, `surface` and `labelmask` has five overloads. A configured source supplies its channel and calibration. Files allow channel and axis selection. Arrays allow pixel size, an affine, or scale and translation in array order. The three array signatures keep those calibration methods mutually exclusive.

Arrays have only level 0. Grid recipes also accept dynamic sampling in RAM. Label meshes use file storage and fixed levels. The adapter checks constraints that depend on the selected file, model or holder at runtime.

The contract checks compare the overloads with the design stubs. The type checks exercise accepted and rejected calls, and the reference checks verify that all five forms render for each recipe.

## 5. Check inference with Pyright

Implemented. [Pyright](../../tests/typing/pyright.json) and [Pyright with the design stubs](../../tests/typing/pyright-stubs.json) check the same [inference contracts](../../tests/typing/check_types.py) and examples as mypy. Both configurations resolve the native node classes. See the [validation commands](README.md#validation).

Pyright 1.1.407 and mypy 2.5.0 agree on the graph edit context, chained nodebpy sockets, shader edits and narrowing of channel and source lookups. A grid import gives `ImportMicroscopyVolume` and `.o.grid` gives `FloatSocketGrid`. A channel lookup keeps both possible branch types until the script checks the channel class.

With the tested bpy 5.2 package, Pyright reports `Unknown` and mypy reports `Any` for `ds.holder.object`, `obj.node_tree`, `raw.node` and `raw.o.grid.socket`. The wrapper and typed socket remain discoverable up to that boundary. `ChannelInput.value` is explicitly `Any` because the Blender interface socket determines its type. These checks cover static inference, not interactive IDE suggestions.

## 7. Review interactive namespace listings

Implemented. `dir()` lists the sorted `__all__` exports at the package root and in `api`, `recipes`, `nodes`, `nodes.geometry` and `nodes.shader`. For example, `dir(micn.recipes)` lists `labelmask`, `surface` and `volume`. Explicit imports and direct attribute access still work for unlisted names. Use `vars(module)` to inspect the full namespace.

Checked all six listings with Blender 5.2’s console completion function. The [runtime tests](../../tests/test_public_api.py) check `dir()`, Python completion and explicit access separately from the step 5 static checks. IDEs that read source directly may display additional names.

## 8. Generate a Markdown API reference

Implemented. The API overview links to `api/microscopynodes-api.md`. [The generator](../../docs_markdown.py) uses the same Griffe objects, Pydantic field handling and node group tables as the HTML reference. MkDocs copies the Markdown as a download on each build.

Run `python -m tests.build_reference site-reference` for a standalone reference build. The [reference tests](../../tests/test_public_api.py) check the download link, internal navigation, exports, members, overload signatures, field descriptions and socket types independently of the handwritten guide.
