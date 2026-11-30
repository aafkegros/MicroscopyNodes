#!/usr/bin/env python3
"""Inspect and resolve an OME-Zarr scene without reading pixel data.

    python scripts/inspect_registration_scene.py /tmp/registration.zarr

Requires clearscale and zarr. Resolution loads each referenced image's metadata;
relations to world start from physical coordinates, not array pixel indices.
"""

import argparse

import clearscale as cs
import zarr


def parse_group(group):
    parsed = cs.OmeZarrGroup.from_group(group)
    if parsed.invalid_objects:
        raise ValueError(parsed.invalid_objects)
    return parsed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path")
    parser.add_argument("--target", default="world", help="scene coordinate system to query")
    args = parser.parse_args()
    root = zarr.open_group(args.path, mode="r")
    parsed = parse_group(root)
    print(repr(parsed))
    if not parsed.scenes:
        parser.error("this group contains no scene")
    scene = parsed.scenes[0]
    print("\nBefore resolving:", scene)
    images = {}
    for path in scene.unresolved_multiscale_paths:
        child = parse_group(root[path])
        if len(child.multiscales) != 1:
            raise ValueError(f"{path}: expected one multiscale image")
        images[path] = child.multiscales[0]
    scene = scene.with_resolved(images)
    if not scene.is_fully_resolved:
        raise ValueError(f"Unresolved scene: {scene}")
    print("\nResolved:", scene)
    for path, multiscale in scene.multiscale_paths.items():
        print(f"\n{path} -> {args.target}:")
        print(scene.relation_from(multiscale, to=args.target))
        for level in multiscale:
            print(f"  level {level}: shape={root[path][level].shape}")


if __name__ == "__main__":
    main()
