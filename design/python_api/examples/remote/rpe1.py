"""Open all four RPE1 fluorescence channels with dynamic resolution in RAM."""
# Blender's Scripting workspace, installed from extensions.blender.org
import bl_ext.blender_org.microscopynodes as micn
# For a local checkout use this import instead
# import microscopynodes as micn

URL = "https://s3.embl.de/microscopynodes/RPE1_4x.zarr"
ds = micn.Dataset(URL, resolution="dynamic")
print(list(ds.volume.channels))
