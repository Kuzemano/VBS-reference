"""Turn a hand-collected CSV of real Skopje addresses into an evaluation set.

Input: a UTF-8 CSV (Excel "CSV UTF-8", Google Sheets, LibreOffice; "," or ";" separated) with columns
``text, coords, source_url, municipality, kind, note``. ``text`` is the address exactly as published.
``coords`` is "lat, lon" as copied from openstreetmap.org (right-click -> "Show address").

Output, next to nothing else: ``<out>/real.jsonl`` ({"id", "text"}) and ``<out>/real_key.jsonl``
({"id", "lat", "lon", "municipality", "kind", "source"}), in the same shape as the other eval sets, so
``python -m scripts.evaluate --pred ... --key <out>/real_key.jsonl --group municipality`` works.

The set is a test set: evaluate on it, never tune on it.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

from geoloc.io import write_jsonl

COLUMNS = ("text", "coords", "source_url", "municipality", "kind", "note")
# Loose box around the City of Skopje: a point outside it is almost surely a copy/paste slip.
LAT_RANGE = (41.85, 42.15)
LON_RANGE = (21.10, 21.70)
_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$")


def parse_coords(value: str) -> tuple[float, float]:
    """Parse "41.99646, 21.43141" (also ";" or space separated) into (lat, lon)."""
    m = _COORD_RE.match(value or "")
    if not m:
        raise ValueError(f"coords {value!r} is not 'lat, lon'")
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
        raise ValueError(f"coords {lat}, {lon} are outside Skopje (lat/lon swapped?)")
    return lat, lon


def read_rows(path: Path) -> list[dict[str, str]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SystemExit(f"{path} is not UTF-8. In Excel use 'Save as -> CSV UTF-8'.") from exc
    header = text.splitlines()[0] if text else ""
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    missing = [c for c in ("text", "coords") if c not in (reader.fieldnames or [])]
    if missing:
        raise SystemExit(f"{path}: missing column(s) {missing}; expected {list(COLUMNS)}")
    return list(reader)


def build(rows: list[dict[str, str]]) -> tuple[list[dict], list[dict], list[str]]:
    queries, key, errors = [], [], []
    seen: set[str] = set()
    for line_no, r in enumerate(rows, start=2):
        text = (r.get("text") or "").strip()
        if not text or "EXAMPLE ROW" in (r.get("note") or ""):
            continue
        try:
            lat, lon = parse_coords(r.get("coords") or "")
        except ValueError as exc:
            errors.append(f"line {line_no}: {exc}")
            continue
        if text in seen:
            errors.append(f"line {line_no}: duplicate text {text!r}")
            continue
        seen.add(text)
        qid = f"real{len(queries) + 1:04d}"
        queries.append({"id": qid, "text": text})
        key.append(
            {
                "id": qid,
                "lat": lat,
                "lon": lon,
                "municipality": (r.get("municipality") or "").strip() or "unknown",
                "kind": (r.get("kind") or "").strip() or "unknown",
                "source": (r.get("source_url") or "").strip(),
            }
        )
    return queries, key, errors


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--csv", type=Path, default=Path("data/real/real_addresses.csv"))
    ap.add_argument("--out", type=Path, default=Path("data/real"))
    ap.add_argument("--force", action="store_true", help="overwrite existing real.jsonl / real_key.jsonl")
    args = ap.parse_args(argv)

    queries, key, errors = build(read_rows(args.csv))
    for e in errors:
        print("ERROR", e)
    if errors:
        print(f"{len(errors)} row(s) need fixing; nothing written.")
        return 1
    if not queries:
        print("No rows found (the example row is skipped).")
        return 1
    q_path, k_path = args.out / "real.jsonl", args.out / "real_key.jsonl"
    if not args.force and (q_path.exists() or k_path.exists()):
        print(f"{q_path} or {k_path} exists; pass --force to overwrite.")
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    write_jsonl(q_path, queries)
    write_jsonl(k_path, key)
    print(f"wrote {len(queries)} queries -> {q_path}, key -> {k_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
