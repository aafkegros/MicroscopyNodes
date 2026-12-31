from pathlib import Path

from .base import DataIO
from ..arrays import len_axis, take_index, to_xyz
from ..mesher import LabelMesher
from ...importing.progress import log


class LabelmaskIO(DataIO):
    _ROOT = Path("{cache_dir}") / "{dataset_hash}" / "{scale}"
    MASK_TEMPLATE = _ROOT / "mask_{resolution}" / "c{channel_ix}_t{t}"
    VDB_TEMPLATE = _ROOT / "mask_openvdb_{resolution}" / MASK_TEMPLATE.name

    def _template(self, ch):
        """One OBJ/CSV pair per frame. Equivalent presets and literal values share a path."""
        template = self.VDB_TEMPLATE if ch.mesher == "openvdb" else self.MASK_TEMPLATE
        mesh = ch.label_mesher()
        if not ch.mesh_parameters:
            return template
        presets = range(4) if ch.mesher == "openvdb" else (mesh.reduction_factor // 30,)
        for preset in presets:
            if mesh.parameters == LabelMesher(ch.mesher, preset).parameters:
                if preset == ch.mesh_resolution:
                    return template
                return Path(str(template).replace("{resolution}", str(preset)))
        suffix = "_".join(f"{key}_{value}" for key, value in mesh.parameters.items())
        return self._ROOT / f"mask_{ch.mesher}_{suffix}" / self.MASK_TEMPLATE.name

    def generate_file_constructors(self, ch):
        template = self._template(ch)
        file_constructors = []
        for t in range(ch.data.frame_start, ch.data.frame_end + 1):
            if t >= len_axis("t", ch.data.axes_order, ch.data.data.shape):
                break
            file_constructors.append({
                **self.base_constructor(ch),
                "scale": ch.data.dataset_resolution,
                "resolution": ch.mesh_resolution,
                "t": t,
                "channel_ix": ch.data.ix,
                "template_str": str(template),
            })
        return file_constructors

    @staticmethod
    def _path(constructor):
        return Path(constructor["template_str"].format(**constructor))

    def cached(self, constructor):
        path = self._path(constructor)
        return path.with_suffix(".obj").is_file() and path.with_suffix(".csv").is_file()

    def export_ch(self, ch, file_constructors):
        mesher = ch.label_mesher()
        if ch.mesher == "openvdb":
            import bpy
            bpy.utils.expose_bundled_modules()
        for constructor in file_constructors:
            if not ch.force_remaking_files and self.cached(constructor):
                continue
            fname = self._path(constructor).with_suffix(".obj")
            fname.parent.mkdir(parents=True, exist_ok=True)
            t = constructor["t"]
            frame = take_index(ch.data.data, t, "t", ch.data.axes_order).compute()
            labels = to_xyz(frame, ch.data.axes_order.replace("t", ""))
            log(f"Meshing timepoint {t}")
            csv = fname.with_suffix(".csv")
            try:
                with fname.open("w", encoding="utf-8", newline="") as obj, csv.open("w", newline="") as ids:
                    ids.write("oid\n")
                    offset = 1  # OBJ indices are one-based across all objects.
                    for oid, vertices, triangles, quads in mesher.iter_objects(labels):
                        log(f"Writing object {oid} at time {t}")
                        obj.write(f"\no {oid}\n")
                        for vertex in vertices:
                            obj.write("v {:.5f} {:.5f} {:.5f}\n".format(*vertex))
                        for faces in (triangles, quads):
                            for face in faces:
                                obj.write("f " + " ".join(str(int(i) + offset) for i in face) + "\n")
                        offset += len(vertices)
                        ids.write(f"{oid}\n")
                    if offset == 1:
                        obj.write("# No labels in this frame\n")
            except Exception:
                fname.unlink(missing_ok=True)
                csv.unlink(missing_ok=True)
                raise

    def get_metadata(self, file_constructors, *, strict=False):
        max_oid = 0
        for constructor in file_constructors:
            path = self._path(constructor).with_suffix(".csv")
            if path.exists():
                with path.open() as ids:
                    for line in ids:
                        if line.strip() and line.strip() != "oid":
                            max_oid = max(max_oid, int(line))
        return {"max": max_oid}
