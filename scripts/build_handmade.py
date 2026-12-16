"""Write the handmade-style sanity set (40 queries) to data/handmade/ (tracked in git).

Usage: python -m scripts.build_handmade [--gazetteer data/processed/gazetteer.jsonl]
           [--out-dir data/handmade] [--seed 20261216] [--force]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from geoloc.generate.handmade import build_handmade
from geoloc.io import read_jsonl, write_jsonl


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gazetteer", type=Path, default=Path("data/processed/gazetteer.jsonl"))
    ap.add_argument("--out-dir", type=Path, default=Path("data/handmade"))
    ap.add_argument("--seed", type=int, default=20261216)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    outs = [args.out_dir / "handmade.jsonl", args.out_dir / "handmade_key.jsonl"]
    for out in outs:
        if out.exists() and not args.force:
            print(f"error: {out} exists; pass --force to overwrite", file=sys.stderr)
            return 2
    queries, keys = build_handmade(read_jsonl(args.gazetteer, strict=True), args.seed)
    write_jsonl(outs[0], queries)
    write_jsonl(outs[1], keys)
    print(f"wrote {len(queries)} queries to {outs[0]} and keys to {outs[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
