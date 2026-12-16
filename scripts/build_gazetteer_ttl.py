"""Build ``gazetteer.ttl`` (RDF + GeoSPARQL WKT geometry) from the frozen PBF and ``gazetteer.jsonl``.

Usage: python -m scripts.build_gazetteer_ttl [--pbf data/macedonia-261212.osm.pbf]
           [--gazetteer data/processed/gazetteer.jsonl] [--out data/processed/gazetteer.ttl]
           [--no-verify] [--force]

The PBF is verified against its published SHA-256 and opened read-only. An existing output is never
overwritten without ``--force``. Deterministic: the same inputs give a byte-identical file. The file is parsed
back with rdflib and compared triple by triple unless ``--no-verify`` is given.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

from geoloc.gazetteer.boundaries import load_boundaries
from geoloc.gazetteer.ttl import (
    PBF_SHA256,
    build_full_graph,
    read_geometries,
    serialise,
    verify_roundtrip,
)
from geoloc.io import read_jsonl

DEFAULT_PBF = Path("data/macedonia-261212.osm.pbf")
DEFAULT_GAZETTEER = Path("data/processed/gazetteer.jsonl")
DEFAULT_OUT = Path("data/processed/gazetteer.ttl")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pbf", type=Path, default=DEFAULT_PBF)
    ap.add_argument("--gazetteer", type=Path, default=DEFAULT_GAZETTEER)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--no-verify", action="store_true", help="skip the parse-back comparison")
    ap.add_argument("--force", action="store_true", help="overwrite an existing output")
    args = ap.parse_args(argv)

    for path in (args.pbf, args.gazetteer):
        if not path.is_file():
            print(f"error: not found: {path}", file=sys.stderr)
            return 2
    digest = sha256_file(args.pbf)
    if digest != PBF_SHA256:
        print(f"error: SHA-256 mismatch for {args.pbf}: {digest} != {PBF_SHA256}", file=sys.stderr)
        return 2
    if args.out.suffix == ".pbf" or args.out.resolve() in (args.pbf.resolve(), args.gazetteer.resolve()):
        print(f"error: refusing to write to {args.out}", file=sys.stderr)
        return 2
    if args.out.exists() and not args.force:
        print(f"error: {args.out} exists; pass --force to overwrite", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    records = read_jsonl(args.gazetteer, strict=True)
    boundary = {
        f"relation/{rid}": poly for rid, poly in load_boundaries(args.pbf).municipality_polygons.items()
    }
    geometries, gstats = read_geometries(args.pbf, records, boundary)
    graph, bstats = build_full_graph(records, geometries, jsonl_sha256=sha256_file(args.gazetteer))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    size = serialise(graph, args.out, n_records=len(records))
    print(f"wrote {args.out}: {size} bytes, {len(graph)} triples, {len(records)} records")
    print(f"geometry source: {dict(sorted(bstats.by_source.items()))}")
    print(f"geometry type: {dict(sorted(bstats.by_type.items()))}")
    print(f"fallback to representative point: {len(bstats.fallback_point)} {bstats.fallback_point[:5]}")
    print(f"invalid geometries (kept as in OSM): {len(gstats.invalid)} {gstats.invalid[:5]}")
    print(f"street members without geometry: {len(gstats.missing_members)} {gstats.missing_members[:5]}")
    print(
        f"representative point = rounded mean of the way nodes: {gstats.rep_point_checked} checked, "
        f"{len(gstats.rep_point_mismatch)} mismatches {gstats.rep_point_mismatch[:5]}"
    )
    print(f"sha256(gazetteer.ttl) = {sha256_file(args.out)}")
    if not args.no_verify:
        problem = verify_roundtrip(graph, args.out)
        if problem:
            print(f"error: round trip failed: {problem}", file=sys.stderr)
            return 1
        print("round trip: parsed file == built graph")
    print(f"build time {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
