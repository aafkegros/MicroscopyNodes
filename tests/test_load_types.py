from .utils import *
import pytest

loadable = [['volume'],['surface'],['labelmask'], [], ['volume', 'surface'], 'mixed']

@pytest.mark.parametrize('load_as', loadable)
@pytest.mark.parametrize('arrtype', ['5D_5cube', '2D_5x10', '5D_nonrect'])
def test_loading_types(arrtype, load_as):
    prep_load(arrtype)

    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = False
        ch.surface = False
        ch.labelmask = False
        load_ch_as = load_as

        if load_as == 'mixed':
            load_ch_as = loadable[ch.ix % 4]
        for setting in load_ch_as:
            setattr(ch, setting, True)

    ch_dicts = do_load()
    check_channels(ch_dicts, test_render=True)
    return


@pytest.mark.parametrize('load_as', [['volume'], ['surface']])
@pytest.mark.parametrize('dtype', [np.float32, np.float16, np.uint8])
def test_loading_dtypes(tmp_path, dtype, load_as):
    z, y, x = np.ogrid[:16, :16, :16]
    sphere = np.exp(-0.5 * (((z - 8) ** 2 + (y - 8) ** 2 + (x - 8) ** 2) / 16.0))
    if np.issubdtype(dtype, np.floating):
        arr = (0.04 + 0.51 * sphere).astype(dtype)
    else:
        max_val = np.iinfo(dtype).max
        arr = np.clip(np.round((0.04 + 0.96 * sphere) * max_val), 0, max_val).astype(dtype)

    path = tmp_path / f'sphere_{np.dtype(dtype).name}.tif'
    if dtype in (np.uint8, np.float32):
        tifffile.imwrite(path, arr, imagej=True, metadata={'axes': 'ZYX'})
    else:
        tifffile.imwrite(path, arr)

    prep_load('5D_5cube')
    bpy.context.scene.MiN_input_file = str(path)
    bpy.context.scene.MiN_unit = 'MICROMETER'

    for ch in bpy.context.scene.MiN_channelList:
        ch.volume = False
        ch.surface = False
        ch.labelmask = False
        for setting in load_as:
            setattr(ch, setting, True)

    ch_dicts = do_load()
    check_channels(ch_dicts, test_render=True)
    return
