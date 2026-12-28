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

Check the live Blender menus and scene enums alongside the positive and negative calls in [check_types.py](check_types.py). The generated reference includes named menu choices alongside the group signatures.

## 4. Improve recipe overloads

Implemented. Each of `volume`, `surface` and `labelmask` has five overloads. A configured source supplies its channel and calibration. Files allow channel and axis selection. Arrays allow pixel size, an affine, or scale and translation in array order. The three array signatures keep those calibration methods mutually exclusive.

Arrays have only level 0. Grid recipes also accept dynamic sampling in RAM. Label meshes use file storage and fixed levels. The adapter checks constraints that depend on the selected file, model or holder at runtime.

The contract checks compare the overloads with the design stubs. The type checks exercise accepted and rejected calls, and the reference checks verify that all five forms render for each recipe.

## 5. Check inference with Pyright

Compare Pyright with the existing mypy checks on the same small scripts. Cover context managers, chained socket access, shader branches and narrowing after live mapping lookups. Record where missing dependency hints cause unknown types. Keep installation work separate.

## 7. Review interactive namespace listings

Compare `dir()` and `__all__` in the public namespaces. Consider a module-level `__dir__` only where it improves interactive completion while preserving existing imports and Blender registration. Check runtime discovery separately from static completion.

## 8. Generate a Markdown API reference

Build a single downloadable reference from the same public descriptions, signatures, Pydantic fields and socket declarations used by the HTML pages. Check export coverage, overloads, socket types and internal links against the generated HTML. Keep the artifact independent of the handwritten guide.
