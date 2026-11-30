#!/usr/bin/env python3
"""Create an OME-Zarr 0.6 registration fixture; requires numpy and zarr 3.

    python scripts/make_registration_scene.py /tmp/registration.zarr

A has ZYX shape (32, 64, 80); B has CZYX shape (3, 40, 72, 96).
Each has two resolution levels. The instrument_a and instrument_b coordinate
systems map into shared world coordinates by independent scales/translations.
B projects out its channel coordinate before spatial registration. Each channel
samples a distinct landmark of the same phantom, so the transforms align them.

All CLI vectors use Z,Y,X order; translations are in micrometers. Registration
is supplied, not estimated. Existing local 0.6 images can be copied with
--source-a and --source-b; these must expose ZYX micrometer coordinates named
physical (or --coordinate-system-a/b). Source data are never modified.
The output directory must not already exist.
"""

import argparse
import copy
import json
from pathlib import Path
import shutil

import numpy as np
import zarr

AXES = [{"name": axis, "type": "space", "unit": "micrometer"} for axis in "zyx"]


def finite_float(value):
    value = float(value)
    if not np.isfinite(value):
        raise argparse.ArgumentTypeError("values must be finite")
    return value


def positive_float(value):
    value = finite_float(value)
    if value <= 0:
        raise argparse.ArgumentTypeError("scales must be positive")
    return value


def validate_source(path, system):
    group = zarr.open_group(str(path), mode="r")
    ome = group.attrs.get("ome", {})
    multiscales = ome.get("multiscales", [])
    if ome.get("version") != "0.6" or len(multiscales) != 1:
        raise ValueError(f"{path}: expected one OME-Zarr 0.6 multiscale image")
    frame = next((f for f in multiscales[0].get("coordinateSystems", []) if f["name"] == system), None)
    if frame is None or frame["axes"] != AXES:
        raise ValueError(f"{path}: {system!r} must have ZYX space axes in micrometers")
    for dataset in multiscales[0]["datasets"]:
        if group[dataset["path"]].ndim != 3:
            raise ValueError(f"{path}: expected three-dimensional arrays")


def synthetic_image(group, scale, translation, system, *, spatial_shape, multichannel):
    axes = copy.deepcopy(AXES)
    if multichannel:
        axes.insert(0, {"name": "c", "type": "channel", "discrete": True})
    datasets = []
    for level in range(2):
        step = 2 ** level
        shape = tuple(size // step for size in spatial_shape)
        spacing = np.array([2.0, 1.0, 1.0]) * step
        world = np.indices(shape, dtype=np.float32) * (spacing * scale)[:, None, None, None]
        world += translation[:, None, None, None]
        landmarks = []
        for center, radii, amplitude in [
            ((26, 30, 32), (8, 12, 7), 50000),
            ((42, 44, 20), (5, 6, 9), 30000),
            ((16, 18, 44), (4, 5, 4), 40000),
        ]:
            distance = sum(((world[i] - center[i]) / radii[i]) ** 2 for i in range(3))
            landmarks.append(amplitude * np.exp(-2 * distance))
        intensity = np.stack(landmarks) if multichannel else np.sum(landmarks, axis=0)
        chunks = tuple(min(32, size) for size in shape)
        pixel_scale = spacing.tolist()
        if multichannel:
            chunks = (1, *chunks)
            pixel_scale.insert(0, 1.0)
        key = str(level)
        group.create_array(
            key, data=np.clip(intensity, 0, 65535).astype(np.uint16),
            chunks=chunks, dimension_names=[axis["name"] for axis in axes],
        )
        datasets.append({
            "path": key,
            "coordinateTransformations": [{
                "type": "scale", "scale": pixel_scale,
                "input": {"path": key}, "output": {"name": system},
            }],
        })
    group.attrs["ome"] = {"version": "0.6", "multiscales": [{
        "coordinateSystems": [{"name": system, "axes": axes}],
        "datasets": datasets,
    }]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    for label, scale, translation in [("a", [1, 1, 1], [0, 0, 0]), ("b", [1, 1.25, 0.8], [4, -8, 12])]:
        parser.add_argument(f"--source-{label}", type=Path)
        parser.add_argument(f"--coordinate-system-{label}", help="default: instrument_a/b for synthetic data, physical for sources")
        parser.add_argument(f"--scale-{label}", nargs=3, type=positive_float, default=scale, metavar=("Z", "Y", "X"))
        parser.add_argument(f"--translation-{label}", nargs=3, type=finite_float, default=translation, metavar=("Z", "Y", "X"))
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    if bool(args.source_a) != bool(args.source_b):
        parser.error("provide both --source-a and --source-b, or neither")
    for label in "ab":
        source = getattr(args, f"source_{label}")
        system = getattr(args, f"coordinate_system_{label}") or ("physical" if source else f"instrument_{label}")
        setattr(args, f"coordinate_system_{label}", system)
        if source:
            validate_source(source, system)
            if source.resolve() in args.output.resolve().parents:
                parser.error("output must not be inside a source directory")
    root = zarr.open_group(str(args.output), mode="w-", zarr_format=3)
    images = root.create_group("images")
    transformations = []
    for label in "ab":
        source = getattr(args, f"source_{label}")
        system = getattr(args, f"coordinate_system_{label}")
        scale = np.asarray(getattr(args, f"scale_{label}"), dtype=float)
        translation = np.asarray(getattr(args, f"translation_{label}"), dtype=float)
        multichannel = source is None and label == "b"
        if source:
            shutil.copytree(source, args.output / "images" / label)
        else:
            synthetic_image(
                images.create_group(label), scale, translation, system,
                spatial_shape=(32, 64, 80) if label == "a" else (40, 72, 96),
                multichannel=multichannel,
            )
        sequence = []
        if multichannel:
            sequence.append({"type": "projectAxis", "droppedInputs": [0], "createdOutputs": []})
        sequence.extend([
            {"type": "scale", "scale": scale.tolist()},
            {"type": "translation", "translation": translation.tolist()},
        ])
        transformations.append({
            "type": "sequence", "input": {"path": f"images/{label}", "name": system},
            "output": {"name": "world"}, "transformations": sequence,
        })
    root.attrs["ome"] = {"version": "0.6", "scene": {
        "coordinateSystems": [{"name": "world", "axes": copy.deepcopy(AXES)}],
        "coordinateTransformations": transformations,
    }}
    print(args.output.resolve() / "zarr.json")
    print(json.dumps(root.attrs["ome"]["scene"], indent=2))


if __name__ == "__main__":
    main()
