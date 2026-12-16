"""Build the canonical gazetteer from the frozen OSM PBF.

Usage: python -m scripts.build_gazetteer [--pbf data/macedonia-261212.osm.pbf]
           [--out data/processed/gazetteer.jsonl] [--report reports/gazetteer_stats.md] [--force]

The PBF is verified against its published SHA-256 and opened read-only. Existing outputs are never
overwritten without ``--force``.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

from geoloc.gazetteer.extract import build_gazetteer_with_stats
from geoloc.gazetteer.report import render_report
from geoloc.io import validate_gazetteer_record, write_jsonl

PBF_SHA256 = "6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78"
DEFAULT_PBF = Path("data/macedonia-261212.osm.pbf")
DEFAULT_OUT = Path("data/processed/gazetteer.jsonl")
DEFAULT_REPORT = Path("reports/gazetteer_stats.md")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pbf", type=Path, default=DEFAULT_PBF)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    ap.add_argument("--force", action="store_true", help="overwrite existing outputs")
    args = ap.parse_args(argv)

    if not args.pbf.is_file():
        print(f"error: PBF not found: {args.pbf}", file=sys.stderr)
        return 2
    digest = sha256_file(args.pbf)
    if digest != PBF_SHA256:
        print(f"error: SHA-256 mismatch for {args.pbf}: {digest} != {PBF_SHA256}", file=sys.stderr)
        return 2
    for target in (args.out, args.report):
        if target.resolve() == args.pbf.resolve() or target.suffix == ".pbf":
            print(f"error: refusing to write to a PBF path: {target}", file=sys.stderr)
            return 2
        if target.exists() and not args.force:
            print(f"error: {target} exists; pass --force to overwrite", file=sys.stderr)
            return 2

    t0 = time.perf_counter()
    records, stats = build_gazetteer_with_stats(args.pbf)
    bad = [(r["osm_id"], p) for r in records if (p := validate_gazetteer_record(r))]
    if bad:
        print(f"error: {len(bad)} records fail schema validation, first: {bad[0]}", file=sys.stderr)
        return 1
    n = write_jsonl(args.out, records)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with open(args.report, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_report(records, stats, digest))
    elapsed = time.perf_counter() - t0
    out_sha = sha256_file(args.out)
    print(f"wrote {n} records to {args.out}")
    print(f"sha256(gazetteer) = {out_sha}")
    print(f"wrote report {args.report}")
    print(f"build time {elapsed:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
