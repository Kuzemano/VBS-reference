"""Write a fixed-seed spot-check sheet of gazetteer records for manual verification on openstreetmap.org.

Usage: python -m scripts.spotcheck_gazetteer [--gazetteer data/processed/gazetteer.jsonl]
           [--out reports/gazetteer_spotcheck.md] [--seed 20261216] [--force]
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from geoloc.io import read_jsonl

PLAN: tuple[tuple[str, int], ...] = (("address", 4), ("poi", 3), ("street", 2), ("place", 1))


def pick(records: list[dict], seed: int) -> list[dict]:
    """Seeded stratified pick: PLAN counts per kind, preferring municipalities not used yet."""
    rng = random.Random(seed)
    chosen: list[dict] = []
    used: set[str] = set()
    for kind, n in PLAN:
        pool = sorted((r for r in records if r["kind"] == kind), key=lambda r: r["osm_id"])
        rng.shuffle(pool)
        picked = 0
        for r in pool:  # first pass: unseen municipalities only
            if picked == n:
                break
            if r["municipality"] not in used:
                chosen.append(r)
                used.add(r["municipality"])
                picked += 1
        for r in pool:  # fallback when fewer unseen municipalities than needed
            if picked == n:
                break
            if r not in chosen:
                chosen.append(r)
                picked += 1
    return chosen


def render(chosen: list[dict], seed: int) -> str:
    lines = [
        "# Gazetteer spot-check (10 records)",
        "",
        f"Fixed seed {seed}; reproduce with `python -m scripts.spotcheck_gazetteer --force`. "
        "Open each link and compare name, street, number and position with the map. "
        "Data: (c) OpenStreetMap contributors, ODbL 1.0.",
        "",
        "Street records are merged from several ways: the link opens the representative (smallest-id) way, "
        "while lat/lon is the mean of all the street's nodes in that municipality and settlement.",
        "",
    ]
    for i, r in enumerate(chosen, start=1):
        names = r["names"]
        extra = (
            f" (+{len(r['members']) - 1} more members)" if r.get("members") and len(r["members"]) > 1 else ""
        )
        lines += [
            f"## {i}. {r['osm_id']} ({r['kind']})",
            "",
            f"- link: https://www.openstreetmap.org/{r['osm_id']}{extra}",
            f"- name: {names['name']}",
            f"- street: {r['street']}",
            f"- housenumber: {r['housenumber']}",
            f"- settlement: {r['settlement']}",
            f"- municipality: {r['municipality']}",
            f"- lat/lon: {r['lat']}, {r['lon']}",
            f"- name:sq / old_name / alt_name: {names['name:sq']} / {names['old_name']} / "
            f"{names['alt_name']}",
            "- verified (y/n): ",
            "",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gazetteer", type=Path, default=Path("data/processed/gazetteer.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("reports/gazetteer_spotcheck.md"))
    ap.add_argument("--seed", type=int, default=20261216)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    if args.out.exists() and not args.force:
        print(f"error: {args.out} exists; pass --force to overwrite", file=sys.stderr)
        return 2
    chosen = pick(read_jsonl(args.gazetteer, strict=True), args.seed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render(chosen, args.seed))
    print(f"wrote {len(chosen)} records to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
