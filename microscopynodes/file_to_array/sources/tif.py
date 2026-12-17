from pathlib import Path

import dask.array as da
import numpy as np
import tifffile


class TifLoader:
    suffixes = (".tif", ".tiff")

    def open_array(self, source, internal_path=None):
        return da.from_zarr(tifffile.imread(source, aszarr=True))

    def native_options(self, input_file, axes_order=None, unit=None, metadata=None):
        from ...data_model import DatasetModel

        metadata = metadata or self.metadata(input_file)
        sizes = [metadata[key] for key in ("x_size", "y_size", "z_size")]
        return [DatasetModel.from_array(
            self.open_array(input_file),
            name=Path(input_file).name,
            source=input_file,
            axes_order=axes_order or metadata["axes_order"],
            affine=np.diag([*sizes, 1]).tolist(),
            unit=unit if unit is not None else metadata["unit"],
        )]

    def metadata(self, input_file):
        with tifffile.TiffFile(input_file) as tif:
            tags = tif.pages[0].tags
            x_size = self._resolution_size(tags, "XResolution", default=1.0)
            metadata = {
                "axes_order": tif.series[0].axes.lower().replace('s', 'c').replace('q', 'z'),
                "unit": None,
                "x_size": x_size,
                "y_size": self._resolution_size(tags, "YResolution", default=x_size),
                "z_size": self._z_size(tif),
            }
            try:
                imagej_metadata = dict(tif.imagej_metadata)
                metadata["unit"] = imagej_metadata.get("unit")
            except TypeError:
                pass
        return metadata

    def _resolution_size(self, tags, name, *, default):
        try:
            numerator, denominator = tags[name].value
            if numerator > 0 and denominator > 0:
                return denominator / numerator
        except (KeyError, TypeError, ValueError):
            pass
        return default

    def _z_size(self, tif):
        try:
            return dict(tif.imagej_metadata)['spacing']
        except Exception:
            return 1.0
