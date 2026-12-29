# Public API checks

Run these commands from `tests/typing/` in a Python 3.13 environment with the project dependencies, mypy and Pyright. The first run of each type checker uses the package source. The second uses the test stubs with the package's native node declarations.

```sh
python check_contract.py
MYPYPATH=../.. python -m mypy --explicit-package-bases --python-version 3.13 \
    --follow-imports=silent --ignore-missing-imports --warn-unused-ignores \
    ../examples check_contract.py check_types.py
MYPYPATH=stubs:../.. python -m mypy --explicit-package-bases --python-version 3.13 \
    --follow-imports=silent --ignore-missing-imports --warn-unused-ignores \
    stubs ../examples check_contract.py check_types.py
pyright --project pyright.json --pythonpath "$(command -v python)"
pyright --project pyright-stubs.json --pythonpath "$(command -v python)"
```

`check_contract.py` compares exports, signatures and node interfaces without importing Blender. `check_types.py` checks inferred types and uses deliberate invalid calls to catch overly permissive signatures. Keep unused-ignore diagnostics enabled.

The [example scripts](../examples/) and their CSV inputs are regression fixtures. Pytest selects the checkout import when running them. The type checks exercise the Blender extension import through `bl_ext/`. Only the examples use the minimal Blender declarations in `pyright_support/`.

For an optional installed-extension check, use a disposable Blender profile with the extension enabled in `user_default`. Running `blender --background --python-exit-code 1 --python ../check_installed.py` resets the scene between scripts and renders selected examples.
