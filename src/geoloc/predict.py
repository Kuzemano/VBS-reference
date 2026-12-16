"""Entrypoint: ``/input`` -> ``/output``.

    python -m geoloc.predict --input <dir> --output <dir> [--mode baseline|pure|hybrid]

Reads ``<input>/queries.jsonl`` and ``<input>/gazetteer/gazetteer.jsonl`` (indexed at startup; no build
artifacts are ever used at runtime) and writes ``<output>/predictions.jsonl``.

Output contract (enforced in :func:`build_predictions`, not merely hoped for):

* exactly one line per distinct input id (first occurrence wins), in input order;
* the id is echoed verbatim, with the same JSON type (a string stays a string, an integer an integer);
* ``lat``/``lon`` are finite, in range, and traceable to a gazetteer record or the documented fallback;
* malformed input lines are skipped with a warning, but when an id can still be recovered from the broken
  text the id is emitted with the fallback location;
* a missing or empty text, a query that matches nothing, and any per-query exception all receive the
  fallback location: the Skopje centre (median lat/lon of the gazetteer's address and poi records),
  or the constant (42.0, 21.43) when the gazetteer is empty or unreadable.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import statistics
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from geoloc.geo import as_finite_float, is_valid_coord
from geoloc.io import iter_jsonl, write_jsonl
from geoloc.retrieval.bm25 import Bm25Baseline

log = logging.getLogger("geoloc.predict")

MODES = ("baseline", "pure", "hybrid")
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/output"
QUERIES_NAME = "queries.jsonl"
GAZETTEER_REL = Path("gazetteer") / "gazetteer.jsonl"
PREDICTIONS_NAME = "predictions.jsonl"
# Used only if the gazetteer has no usable address/poi records. Central Skopje.
FALLBACK_CONSTANT: tuple[float, float] = (42.0, 21.43)
CENTRE_KINDS = frozenset({"address", "poi"})

# Gazetteer fields kept in memory (everything else, e.g. "tags" and "members", is dropped on load).
_KEEP_FIELDS = ("osm_id", "kind", "names", "street", "housenumber", "settlement", "municipality")
_ID_IN_BROKEN_LINE = re.compile(r'"id"\s*:\s*("(?:[^"\\\n]|\\.)*"|-?\d+)')


# ----------------------------------------------------------------------------------------------
# Gazetteer
# ----------------------------------------------------------------------------------------------
def load_gazetteer(path: Path) -> list[dict[str, Any]]:
    """Read gazetteer records, skipping rows with missing/invalid lat/lon. Never raises on bad content.

    Returns slim dicts (schema fields plus float ``lat``/``lon``) in file order. An unreadable or
    missing file yields an empty list (the caller then uses the constant fallback).
    """
    records: list[dict[str, Any]] = []
    skipped = 0
    try:
        for row in iter_jsonl(path):
            if not is_valid_coord(row.get("lat"), row.get("lon")):
                skipped += 1
                continue
            rec = {k: row.get(k) for k in _KEEP_FIELDS}
            rec["lat"] = float(row["lat"])
            rec["lon"] = float(row["lon"])
            records.append(rec)
    except (OSError, UnicodeError, ValueError) as exc:
        log.error("cannot read gazetteer %s: %s (using what was read: %d records)", path, exc, len(records))
    if skipped:
        log.warning("gazetteer: skipped %d rows with missing or invalid lat/lon", skipped)
    return records


def city_centre(records: Iterable[dict[str, Any]]) -> tuple[float, float]:
    """Median lat/lon of the address and poi records; the constant if there are none."""
    pts = [(r["lat"], r["lon"]) for r in records if r.get("kind") in CENTRE_KINDS]
    if not pts:
        return FALLBACK_CONSTANT
    return (
        float(statistics.median(p[0] for p in pts)),
        float(statistics.median(p[1] for p in pts)),
    )


# ----------------------------------------------------------------------------------------------
# Queries
# ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class QueryRow:
    """One accepted input query. ``text`` is ``None`` when it was missing or not a string."""

    id: Any
    text: str | None


def _valid_id(val: object) -> bool:
    """Ids we can echo verbatim as JSON: strings, integers and finite floats (not bool/null/containers)."""
    if isinstance(val, bool):
        return False
    return isinstance(val, str | int) or (isinstance(val, float) and as_finite_float(val) is not None)


def parse_query_line(line: str) -> QueryRow | None:
    """Parse one JSONL line. ``None`` means "no id could be recovered, skip the line"."""
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, RecursionError, ValueError):
        m = _ID_IN_BROKEN_LINE.search(line)
        if m:
            try:
                qid = json.loads(m.group(1))
            except ValueError:
                return None
            if _valid_id(qid):
                return QueryRow(qid, None)
        return None
    if not isinstance(obj, dict) or "id" not in obj or not _valid_id(obj["id"]):
        return None
    text = obj.get("text")
    return QueryRow(obj["id"], text if isinstance(text, str) else None)


def read_queries(path: Path) -> list[QueryRow]:
    """Read queries in file order (duplicates and all). Raises ``OSError`` if the file is unreadable."""
    raw = path.read_bytes().decode("utf-8-sig", errors="replace")
    rows: list[QueryRow] = []
    # Split on "\n" only: str.splitlines() would also split on U+2028/U+0085 inside JSON strings.
    for lineno, line in enumerate(raw.split("\n"), start=1):
        line = line.strip(" \t\r")
        if not line:
            continue
        row = parse_query_line(line)
        if row is None:
            log.warning("%s:%d: skipping malformed line (no recoverable id): %.80r", path, lineno, line)
            continue
        rows.append(row)
    return rows


# ----------------------------------------------------------------------------------------------
# Prediction
# ----------------------------------------------------------------------------------------------
@dataclass
class RunStats:
    n_input_lines: int = 0
    n_output: int = 0
    n_duplicates: int = 0
    n_fallback_empty: int = 0
    n_fallback_nomatch: int = 0
    n_fallback_error: int = 0
    n_gazetteer: int = 0
    index_seconds: float = 0.0
    predict_seconds: float = 0.0
    total_seconds: float = 0.0
    centre: tuple[float, float] = field(default=FALLBACK_CONSTANT)


def _row(qid: Any, lat: float, lon: float, osm_id: Any = None) -> dict[str, Any]:
    row: dict[str, Any] = {"id": qid, "lat": lat, "lon": lon}
    if isinstance(osm_id, str) and osm_id:
        row["osm_id"] = osm_id
    return row


def build_predictions(
    queries: Iterable[QueryRow],
    locate: Callable[[str], dict[str, Any] | None],
    centre: tuple[float, float],
    stats: RunStats | None = None,
) -> list[dict[str, Any]]:
    """One prediction row per distinct id, in input order, with every row validated.

    ``locate(text)`` returns the chosen gazetteer record (needs ``lat``/``lon``, optional ``osm_id``)
    or ``None`` for "no match". Anything else (empty text, ``None``, an exception, invalid coordinates)
    yields the fallback ``centre``.
    """
    stats = stats if stats is not None else RunStats()
    if not is_valid_coord(*centre):
        centre = FALLBACK_CONSTANT
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for q in queries:
        stats.n_input_lines += 1
        key = (type(q.id).__name__, json.dumps(q.id, ensure_ascii=False))
        if key in seen:
            stats.n_duplicates += 1
            log.warning("duplicate id %r: keeping the first occurrence only", q.id)
            continue
        seen.add(key)
        if q.text is None or not q.text.strip():
            stats.n_fallback_empty += 1
            out.append(_row(q.id, *centre))
            continue
        try:
            rec = locate(q.text)
        except Exception as exc:  # noqa: BLE001 - one bad query must never lose the whole run
            stats.n_fallback_error += 1
            log.warning("id %r: %s while locating, using fallback: %s", q.id, type(exc).__name__, exc)
            out.append(_row(q.id, *centre))
            continue
        if rec is None or not is_valid_coord(rec.get("lat"), rec.get("lon")):
            stats.n_fallback_nomatch += 1
            out.append(_row(q.id, *centre))
            continue
        out.append(_row(q.id, float(rec["lat"]), float(rec["lon"]), rec.get("osm_id")))
    stats.n_output = len(out)
    return out


def check_contract(rows: list[dict[str, Any]]) -> None:
    """Assert the invariants of the output rows (ids unique, finite in-range coordinates)."""
    ids = {(type(r["id"]).__name__, json.dumps(r["id"], ensure_ascii=False)) for r in rows}
    if len(ids) != len(rows):
        raise AssertionError("duplicate ids in output")
    for r in rows:
        if not is_valid_coord(r["lat"], r["lon"]) or not all(math.isfinite(r[k]) for k in ("lat", "lon")):
            raise AssertionError(f"invalid coordinates for id {r['id']!r}")


def run(input_dir: Path, output_dir: Path, mode: str = "baseline") -> RunStats:
    """Full pipeline. Always writes ``<output_dir>/predictions.jsonl`` (possibly empty)."""
    t0 = time.perf_counter()
    stats = RunStats()
    if mode != "baseline":
        log.warning("mode %r is not implemented yet: using the BM25 baseline", mode)

    gaz_path = input_dir / GAZETTEER_REL
    records = load_gazetteer(gaz_path)
    stats.n_gazetteer = len(records)
    stats.centre = city_centre(records)
    log.info("gazetteer: %d usable records; fallback centre %.6f, %.6f", len(records), *stats.centre)

    t1 = time.perf_counter()
    model = Bm25Baseline(records)
    stats.index_seconds = time.perf_counter() - t1
    log.info("indexed %d records, %d terms in %.2f s", len(records), model.index.n_terms, stats.index_seconds)

    queries_path = input_dir / QUERIES_NAME
    try:
        queries = read_queries(queries_path)
    except OSError as exc:
        log.error("cannot read %s: %s; writing an empty predictions file", queries_path, exc)
        queries = []

    t2 = time.perf_counter()
    rows = build_predictions(queries, model.predict, stats.centre, stats)
    stats.predict_seconds = time.perf_counter() - t2
    check_contract(rows)
    write_jsonl(output_dir / PREDICTIONS_NAME, rows)

    stats.total_seconds = time.perf_counter() - t0
    per_q = 1000.0 * stats.predict_seconds / max(1, stats.n_output)
    log.info(
        "done: %d predictions (%d duplicates dropped; fallback: %d empty, %d no-match, %d error) "
        "in %.2f s total (index %.2f s, %.3f ms/query)",
        stats.n_output,
        stats.n_duplicates,
        stats.n_fallback_empty,
        stats.n_fallback_nomatch,
        stats.n_fallback_error,
        stats.total_seconds,
        stats.index_seconds,
        per_q,
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m geoloc.predict", description=__doc__.split("\n\n")[0])
    ap.add_argument("--input", default=os.environ.get("GEOLOC_INPUT", DEFAULT_INPUT), help="input directory")
    ap.add_argument(
        "--output", default=os.environ.get("GEOLOC_OUTPUT", DEFAULT_OUTPUT), help="output directory"
    )
    ap.add_argument("--mode", choices=MODES, default="baseline")
    args = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    input_dir, output_dir = Path(args.input), Path(args.output)
    run(input_dir, output_dir, args.mode)
    # Exit status 1 (with an empty predictions file already written) only if there was no queries file.
    return 0 if (input_dir / QUERIES_NAME).is_file() else 1


if __name__ == "__main__":
    sys.exit(main())
