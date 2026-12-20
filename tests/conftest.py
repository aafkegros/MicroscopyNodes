from pathlib import Path

import pytest
import bpy
import microscopynodes
import shutil, os
import gc, time

microscopynodes._test_register()

@pytest.fixture
def example(sources):
    """Run a standalone Blender example with the checkout import selected."""
    def run(name, *, main=True):
        script = Path(__file__).parents[1] / "design/python_api/examples" / f"{name}.py"
        code = script.read_text().replace("import bl_ext.blender_org.microscopynodes as micn",
                                         "import microscopynodes as micn")
        namespace = {"__name__": "__main__" if main else name}
        exec(compile(code, script.name, "exec"), namespace)
        return namespace

    return run


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    import microscopynodes
    # regrettably necessary, pytest segfaults if properties
    # with callback functions stay alive

    UPDATE_PROPS = [
        'MiN_input_file',
        'MiN_axes_order',
        'MiN_channel_nr',
        'MiN_reload',
    ]
    deleted = 0
    for prop in UPDATE_PROPS:
        try:
            delattr(bpy.types.Scene, prop)
            deleted += 1
        except:
            print(f"{prop} not found")

    try:
        microscopynodes.unregister()
    except Exception as e:
        print(f"Warning during unregister: {e}")
    test_folder = os.path.join(os.path.dirname(os.path.realpath(__file__)), "tmp_test_data")
    try:
        if os.path.isdir(test_folder):
            gc.collect()
            time.sleep(0.1)  # give Windows a moment
            shutil.rmtree(test_folder, ignore_errors=True)
    except Exception as e:
        print(e)
    # print(f'called session finish, {deleted} properties deleted')
    # raise ValueError