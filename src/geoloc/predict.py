"""Entrypoint: ``/input`` -> ``/output``.

    python -m geoloc.predict --input <dir> --output <dir> [--mode pure|baseline|hybrid]

Reads ``<input>/queries.jsonl`` and ``<input>/gazetteer/gazetteer.jsonl`` (indexed at startup; no build
artifacts are ever used at runtime) and writes ``<output>/predictions.jsonl``.

Modes: ``hybrid`` (default since M3, the Hybrid submission: IR candidates + a knowledge graph of the
gazetteer queried with SPARQL, see ``geoloc.hybrid`` and ``geoloc.kg``), ``pure`` (the Pure-IR submission:
BM25F + n-gram TF-IDF, see ``geoloc.retrieval.pure``) and ``baseline`` (the frozen Predlog 4.1 BM25
reference). Degradation: a hybrid failure falls back to the pure ranking (per query or for the whole
run), then to the baseline ranker, then to the centre.

Output contract (enforced in :func:`build_predictions`, not merely hoped for):

* exactly one line per distinct input id (first occurrence wins), in input order;
* the id is echoed verbatim, with the same JSON type (a string stays a string, an integer an integer);
* ``lat``/``lon`` are finite, in range, and traceable to a gazetteer record or the documented fallback;
* malformed input lines are skipped with a warning, but when an id can still be recovered from the broken
  text the id is emitted with the fallback location (a fully parsed later row with the same id replaces it);
* no failure whatsoever (gazetteer, index, prediction, even MemoryError) may leave the output empty: the last
  resort is the fallback location for every query id that could be read;
* a missing or empty text, a query that matches nothing, and any per-query exception all receive the
  fallback location: the Skopje centre (median lat/lon of the gazetteer's address and poi records),
  or the constant (42.0, 21.43) when the gazetteer is empty or unreadable.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from geoloc.geo import as_finite_float, is_valid_coord, parse_coord
from geoloc.io import clean_line, iter_jsonl, write_jsonl
from geoloc.retrieval.bm25 import Bm25Baseline
from geoloc.retrieval.pure import BATCH_SIZE, LADDER, Candidate, PureRetriever

log = logging.getLogger("geoloc.predict")

MODES = ("baseline", "pure", "hybrid")
IMPLEMENTED_MODES = ("baseline", "pure", "hybrid")
DEFAULT_MODE = "hybrid"
DEFAULT_VARIANT = (
    "D"  # step of the ablation ladder (geoloc.retrieval.pure.LADDER); D is the production setting
)
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/output"
QUERIES_NAME = "queries.jsonl"
GAZETTEER_REL = Path("gazetteer") / "gazetteer.jsonl"
TTL_REL = Path("gazetteer") / "gazetteer.ttl"
PREDICTIONS_NAME = "predictions.jsonl"
# Used only if the gazetteer has no usable address/poi records. Central Skopje.
FALLBACK_CONSTANT: tuple[float, float] = (42.0, 21.43)
CENTRE_KINDS = frozenset({"address", "poi"})
MODE_ENV = "GEOLOC_MODE"  # default mode of the command line (the image sets it from its MODE build argument)
BACKUP_ENV = "GEOLOC_BACKUP_GAZETTEER"
DEFAULT_BACKUP = "/opt/geoloc/gazetteer.jsonl"  # baked into the image: our own extraction of the same map
MIN_USABLE_RECORDS = 1000  # fewer usable organiser records than this: the backup gazetteer is used instead
# Fixed synonym table for gazetteer "kind" labels (I/O normalisation: strip, lower-case, then this table).
KIND_SYNONYMS: dict[str, str] = {
    **dict.fromkeys(("address", "addr", "house"), "address"),
    **dict.fromkeys(("poi", "named_object", "amenity", "shop", "object"), "poi"),
    # not "way": an OSM element type (node/way/relation) in a kind column would make buildings streets
    **dict.fromkeys(("street", "highway", "road"), "street"),
    **dict.fromkeys(("place", "settlement", "municipality", "admin", "locality"), "place"),
}
CANDIDATES_K = 50

# Gazetteer fields kept in memory (everything else, e.g. "tags" and "members", is dropped on load).
_KEEP_FIELDS = ("osm_id", "kind", "names", "street", "housenumber", "settlement", "municipality")
# Id of a line that is not valid JSON: a complete JSON string or a number in the full JSON number grammar
# (not followed by anything that would make it a different token, e.g. "007" or "1.5x").
_ID_IN_BROKEN_LINE = re.compile(
    r'"id"\s*:\s*("(?:[^"\\\n]|\\.)*"|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.+-]))'
)


# ----------------------------------------------------------------------------------------------
# Gazetteer
# ----------------------------------------------------------------------------------------------
USABLE_FRACTION_ERROR = 0.5  # log at ERROR level if fewer than this share of non-empty lines is usable


def normalise_kind(kind: Any, unknown: Counter[str] | None = None) -> Any:
    """Canonical ``kind`` (``address``/``poi``/``street``/``place``) for a label, by a fixed synonym table.

    The label is stripped and lower-cased first. A label that is not in the table is returned unchanged (and
    counted in ``unknown``); a non-string is returned unchanged.
    """
    if not isinstance(kind, str):
        return kind
    canon = KIND_SYNONYMS.get(kind.strip().lower())
    if canon is None:
        if unknown is not None:
            unknown[kind] += 1
        return kind
    return canon


def gazetteer_candidates(input_dir: Path) -> list[Path]:
    """Where the organisers' gazetteer may be, in search order (existing files only).

    ``<input>/gazetteer/gazetteer.jsonl``, ``<input>/gazetteer.jsonl``, then the only ``*.jsonl`` or
    ``*.jsonl.gz`` inside ``<input>/gazetteer/``.
    """
    out = [p for p in (input_dir / GAZETTEER_REL, input_dir / "gazetteer.jsonl") if p.is_file()]
    folder = input_dir / "gazetteer"
    if folder.is_dir():
        files = sorted(
            p for p in folder.iterdir() if p.is_file() and p.name.endswith((".jsonl", ".jsonl.gz"))
        )
        if len(files) == 1 and files[0] not in out:
            out.append(files[0])
    return out


def load_gazetteer_with_backup(input_dir: Path, report: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """The organisers' gazetteer, or our baked backup when theirs has fewer than ``MIN_USABLE_RECORDS``.

    The first candidate (see :func:`gazetteer_candidates`) with enough usable records wins. If none has, the
    backup (``$GEOLOC_BACKUP_GAZETTEER``, default ``/opt/geoloc/gazetteer.jsonl``) is used when it exists and
    has more records, with an ERROR in the log; otherwise the largest organiser result is returned (possibly
    tiny or empty: the caller then uses the constant fallback).
    """
    best: list[dict[str, Any]] = []
    for path in gazetteer_candidates(input_dir) or [input_dir / GAZETTEER_REL]:
        counters: dict[str, int] = {}
        records = load_gazetteer(path, counters)
        if len(records) >= MIN_USABLE_RECORDS:
            if report is not None:
                report.update(counters)
            return records
        if len(records) > len(best):
            best = records
            if report is not None:
                report.update(counters)
    backup = Path(os.environ.get(BACKUP_ENV, DEFAULT_BACKUP))
    if backup.is_file():
        counters = {}
        records = load_gazetteer(backup, counters)
        if len(records) > len(best):
            log.error(
                "organiser gazetteer under %s has only %d usable records (< %d): USING THE BACKUP %s "
                "(%d records)",
                input_dir,
                len(best),
                MIN_USABLE_RECORDS,
                backup,
                len(records),
            )
            if report is not None:
                report.update(counters)
            return records
    if len(best) < MIN_USABLE_RECORDS:
        log.warning(
            "gazetteer under %s has only %d usable records (< %d) and no larger backup is available at %s",
            input_dir,
            len(best),
            MIN_USABLE_RECORDS,
            backup,
        )
    return best


def load_gazetteer(path: Path, report: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Read gazetteer records, skipping unusable rows. Never raises on bad content.

    Returns slim dicts (schema fields plus float ``lat``/``lon``) in file order. ``lat``/``lon`` may be
    numbers or finite numeric strings. An unreadable or missing file yields what was read so far (possibly
    nothing; the caller then uses the constant fallback). A summary (lines read, records kept, rows dropped
    by reason) is always logged, at ERROR level when fewer than half of the non-empty lines are usable.
    If ``report`` is given it receives the counters.
    """
    records: list[dict[str, Any]] = []
    st: dict[str, int] = {}
    bad_coord = 0
    read_error = ""
    kinds: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    try:
        for row in iter_jsonl(path, stats=st):
            coord = parse_coord(row.get("lat"), row.get("lon"))
            if coord is None:
                bad_coord += 1
                continue
            rec = {k: row.get(k) for k in _KEEP_FIELDS}
            rec["lat"], rec["lon"] = coord
            rec["kind"] = normalise_kind(rec["kind"], unknown)
            kinds[str(rec["kind"])] += 1
            records.append(rec)
    except Exception as exc:  # noqa: BLE001 - incl. OSError, MemoryError, RecursionError: keep what we have
        read_error = f"{type(exc).__name__}: {exc}"
        log.error("cannot (fully) read gazetteer %s: %s (using what was read)", path, read_error)
    if kinds:
        log.info("gazetteer kinds: %s", ", ".join(f"{k}={n}" for k, n in sorted(kinds.items())))
    if unknown:
        log.warning(
            "gazetteer has unknown kind labels (kept as they are; treated as POIs): %s",
            ", ".join(f"{k!r} x{n}" for k, n in sorted(unknown.items())),
        )
    non_empty = st.get("lines", 0)
    kept = len(records)
    counters = {
        "lines": non_empty,
        "blank": st.get("blank", 0),
        "kept": kept,
        "dropped_invalid_json": st.get("invalid_json", 0),
        "dropped_non_object": st.get("non_object", 0),
        "dropped_bad_coord": bad_coord,
    }
    if report is not None:
        report.update(counters)
    summary = (
        f"gazetteer {path}: {non_empty} non-empty lines, {kept} records kept; dropped: "
        f"{counters['dropped_invalid_json']} invalid JSON, {counters['dropped_non_object']} non-object, "
        f"{bad_coord} bad lat/lon" + (f"; READ ERROR {read_error}" if read_error else "")
    )
    if non_empty == 0 or kept < USABLE_FRACTION_ERROR * non_empty:
        log.error("%s -- FEWER THAN 50%% OF LINES USABLE, continuing with what loaded", summary)
    elif non_empty > kept or read_error:
        log.warning(summary)
    else:
        log.info(summary)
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
    """One accepted input query. ``text`` is ``None`` when it was missing or not a string.

    ``recovered`` marks a row whose line was not valid JSON and only its id could be salvaged.
    """

    id: Any
    text: str | None
    recovered: bool = False


def _valid_id(val: object) -> bool:
    """Ids we can echo verbatim as JSON: strings, integers and finite floats (not bool/null/containers)."""
    if isinstance(val, bool):
        return False
    return isinstance(val, str | int) or (isinstance(val, float) and as_finite_float(val) is not None)


def parse_query_line(line: str) -> QueryRow | None:
    """Parse one JSONL line. ``None`` means "no id could be recovered, skip the line"."""
    line = clean_line(line)
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):  # JSONDecodeError is a ValueError
        m = _ID_IN_BROKEN_LINE.search(line)
        if m:
            try:
                qid = json.loads(m.group(1))
            except (ValueError, RecursionError):
                return None
            if _valid_id(qid):
                return QueryRow(qid, None, recovered=True)
        return None
    if not isinstance(obj, dict) or "id" not in obj or not _valid_id(obj["id"]):
        return None
    text = obj.get("text")
    return QueryRow(obj["id"], text if isinstance(text, str) else None)


def _open_query_file(path: Path):
    """Text stream over the queries: universal newlines (``\\n``, ``\\r\\n``, ``\\r``), bad bytes replaced."""
    with open(path, "rb") as fh:
        head = fh.read(4)
    # A UTF-16/32 file (BOM) is decoded properly instead of becoming unreadable junk.
    if head.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        enc = "utf-32"
    elif head.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16"
    else:
        enc = "utf-8-sig"
    # newline=None: "\r\n" and a lone "\r" both end a line. JSON strings cannot hold a raw CR or LF, so this
    # is safe; U+2028/U+0085 are NOT line breaks for file iteration, so they stay inside strings.
    return open(path, encoding=enc, errors="replace", newline=None)


def iter_queries(path: Path) -> Iterator[QueryRow]:
    """Yield queries in file order (duplicates and all). Raises ``OSError`` if the file is unreadable."""
    with _open_query_file(path) as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = clean_line(raw)  # strips NBSP, form feed and a stray U+FEFF too
            if not line:
                continue
            try:
                row = parse_query_line(line)
            except Exception as exc:  # noqa: BLE001 - a bad line must never stop the reading
                log.warning("%s:%d: %s while parsing a line, skipping it", path, lineno, type(exc).__name__)
                continue
            if row is None:
                log.warning("%s:%d: skipping malformed line (no recoverable id): %.80r", path, lineno, line)
                continue
            yield row


def read_queries(path: Path) -> list[QueryRow]:
    """All queries of the file as a list. Raises ``OSError`` if the file is unreadable."""
    return list(iter_queries(path))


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
    n_contract_repairs: int = 0
    n_hybrid_fallback: int = 0  # queries whose hybrid resolution failed and used the pure ranking
    hybrid_error: str = ""  # non-empty if the hybrid layer could not be built or run (pure ranking used)
    kg_info: str = ""
    n_gazetteer: int = 0
    index_seconds: float = 0.0
    predict_seconds: float = 0.0
    total_seconds: float = 0.0
    centre: tuple[float, float] = field(default=FALLBACK_CONSTANT)
    fatal_error: str = ""  # non-empty if the last-resort guard fired (output is then all fallback rows)
    queries_error: str = ""  # non-empty if reading the queries failed (output has the ids read before)
    output_error: str = ""  # non-empty if the final predictions file could not be written
    output_ok: bool = False  # a complete predictions file (final or provisional) exists at the end of the run


def _row(qid: Any, lat: float, lon: float, osm_id: Any = None) -> dict[str, Any]:
    row: dict[str, Any] = {"id": qid, "lat": lat, "lon": lon}
    if isinstance(osm_id, str) and osm_id:
        row["osm_id"] = osm_id
    return row


def _id_key(qid: Any) -> tuple[str, str]:
    return (type(qid).__name__, json.dumps(qid, ensure_ascii=False))


def dedupe_queries(queries: Iterable[QueryRow], stats: RunStats | None = None) -> list[QueryRow]:
    """One query per distinct id (first occurrence position and priority), in input order.

    The first fully parsed row wins over later duplicates; a fully parsed row replaces an earlier
    recovered-only row (broken line, id salvaged) with the same id.
    """
    stats = stats if stats is not None else RunStats()
    uniq: list[QueryRow] = []
    pos: dict[tuple[str, str], int] = {}
    for q in queries:
        stats.n_input_lines += 1
        key = _id_key(q.id)
        i = pos.get(key)
        if i is None:
            pos[key] = len(uniq)
            uniq.append(q)
            continue
        stats.n_duplicates += 1
        if uniq[i].recovered and not q.recovered:
            log.warning("duplicate id %r: a fully parsed row replaces the earlier broken line", q.id)
            uniq[i] = q
        else:
            log.warning("duplicate id %r: keeping the first occurrence only", q.id)
    return uniq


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
    for q in dedupe_queries(queries, stats):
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


def check_contract(
    rows: list[dict[str, Any]],
    centre: tuple[float, float] = FALLBACK_CONSTANT,
    stats: RunStats | None = None,
) -> list[dict[str, Any]]:
    """Return the rows with the output invariants enforced; never raises.

    A row with invalid coordinates (or a missing lat/lon) gets ``centre`` (the constant if ``centre`` is
    itself invalid) and loses its ``osm_id``; a later row repeating an id is dropped. Every repair is logged.
    """
    if not is_valid_coord(*centre):
        centre = FALLBACK_CONSTANT
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for r in rows:
        key = _id_key(r["id"])
        if key in seen:
            log.error("contract: dropping a repeated output row for id %r", r["id"])
            if stats is not None:
                stats.n_contract_repairs += 1
            continue
        seen.add(key)
        if not is_valid_coord(r.get("lat"), r.get("lon")):
            log.error(
                "contract: invalid coordinates (%r, %r) for id %r; replaced by the fallback centre",
                r.get("lat"),
                r.get("lon"),
                r["id"],
            )
            if stats is not None:
                stats.n_contract_repairs += 1
            r = _row(r["id"], *centre)
        out.append(r)
    return out


def _candidate_rows(
    model: Bm25Baseline, queries: list[QueryRow], k: int = CANDIDATES_K
) -> list[dict[str, Any]]:
    """Top-``k`` baseline candidates per (deduplicated) query, for recall@k measurement."""
    rows: list[dict[str, Any]] = []
    for q in queries:
        cands: list[dict[str, Any]] = []
        if q.text and q.text.strip():
            try:
                for idx, _score in model.search(q.text, k):
                    rec = model.records[idx]
                    cands.append({"osm_id": rec.get("osm_id"), "lat": rec["lat"], "lon": rec["lon"]})
            except Exception as exc:  # noqa: BLE001
                log.warning("candidates for id %r failed: %s", q.id, type(exc).__name__)
        rows.append({"id": q.id, "candidates": cands})
    return rows


def _pure_search(
    retriever: PureRetriever, queries: list[QueryRow], k: int = CANDIDATES_K
) -> dict[str, list[Candidate] | Exception]:
    """Top-``k`` candidates for every distinct query text, computed in batches.

    A batch that raises is redone text by text, so one pathological query only loses itself (its slot
    holds the exception, which :func:`build_predictions` turns into the fallback location).
    """
    texts = list(dict.fromkeys(q.text for q in queries if q.text is not None and q.text.strip()))
    out: dict[str, list[Candidate] | Exception] = {}
    for start in range(0, len(texts), BATCH_SIZE):
        chunk = texts[start : start + BATCH_SIZE]
        try:
            for t, cands in zip(chunk, retriever.search_batch(chunk, k), strict=True):
                out[t] = cands
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "batch of %d queries failed (%s); retrying one by one", len(chunk), type(exc).__name__
            )
            for t in chunk:
                try:
                    out[t] = retriever.search_batch([t], k)[0]
                except Exception as exc1:  # noqa: BLE001
                    out[t] = exc1
    return out


def _pure_candidate_rows(
    retriever: PureRetriever,
    queries: list[QueryRow],
    found: dict[str, list[Candidate] | Exception],
    chosen: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Top-50 IR candidates per query; in hybrid mode the resolved point (the prediction) comes first."""
    rows: list[dict[str, Any]] = []
    for q in queries:
        res = found.get(q.text) if q.text is not None else None
        cands = []
        pick = chosen.get(q.text) if chosen is not None and q.text is not None else None
        if pick is not None and not isinstance(pick, Exception) and pick.route != "fallback":
            cands.append({"osm_id": pick.osm_id, "lat": pick.lat, "lon": pick.lon, "score": 1.0})
        if isinstance(res, list):
            for c in res:
                rec = retriever.records[c.index]
                cands.append(
                    {
                        "osm_id": rec.get("osm_id"),
                        "lat": rec["lat"],
                        "lon": rec["lon"],
                        "score": round(c.score, 6),
                    }
                )
        rows.append({"id": q.id, "candidates": cands})
    return rows


def _write_candidates(path: Path, rows: list[dict[str, Any]]) -> None:
    try:
        n = write_jsonl(path, rows)
        log.info("wrote top-%d candidates for %d queries to %s", CANDIDATES_K, n, path)
    except Exception as exc:  # noqa: BLE001 - diagnostics only, never at the cost of predictions
        log.error("could not write candidates to %s: %s", path, exc)


def _build_hybrid(
    records: list[dict[str, Any]], retriever: PureRetriever, input_dir: Path, stats: RunStats
) -> Any | None:
    """The hybrid resolver (IR + knowledge graph), or ``None`` when it cannot be built (pure is used)."""
    t = time.perf_counter()
    try:
        from geoloc.hybrid import HybridResolver
        from geoloc.kg import GazetteerKG

        kg = GazetteerKG.build(records, input_dir / TTL_REL)
        resolver = HybridResolver(records, retriever, kg, centre=stats.centre)
        stats.kg_info = f"{kg.source}: {kg.stats()}" + (f" ({kg.note})" if kg.note else "")
        log.info("hybrid index built in %.1f s; KG %s", time.perf_counter() - t, stats.kg_info)
        return resolver
    except Exception as exc:  # noqa: BLE001 - hybrid is an improvement on pure, never a reason to lose the run
        stats.hybrid_error = f"{type(exc).__name__}: {exc}"
        log.exception("hybrid layer could not be built (%s); using the pure ranking", exc)
        return None


def _hybrid_resolve(resolver: Any, queries: list[QueryRow], stats: RunStats) -> dict[str, Any] | None:
    """Hybrid resolution of every distinct query text; ``None`` if the whole pass failed (pure answers)."""
    texts = list(dict.fromkeys(q.text for q in queries if q.text is not None and q.text.strip()))
    try:
        return dict(zip(texts, resolver.resolve_all(texts), strict=True))
    except Exception as exc:  # noqa: BLE001
        stats.hybrid_error = f"{type(exc).__name__}: {exc}"
        log.exception("hybrid resolution failed (%s); using the pure ranking", exc)
        return None


def _complete_file(path: Path, n_rows: int) -> bool:
    """True if ``path`` holds ``n_rows`` lines (the provisional file has one line per accepted query)."""
    try:
        with open(path, "rb") as fh:
            return sum(1 for line in fh if line.strip()) == n_rows
    except OSError:
        return False


def _write_provisional(
    output_dir: Path, make_rows: Callable[[], list[dict[str, Any]]], centre: tuple[float, float]
) -> None:
    """Atomically store a complete, contract-valid predictions file early in the run (never raises)."""
    try:
        rows = check_contract(make_rows(), centre)
        write_jsonl(output_dir / PREDICTIONS_NAME, rows, skip_bad_rows=True)
        log.info("provisional predictions written (%d rows)", len(rows))
    except Exception as exc:  # noqa: BLE001 - a missing provisional file must not stop the run
        log.error("could not write the provisional predictions: %s: %s", type(exc).__name__, exc)


def _predict_all(
    input_dir: Path,
    output_dir: Path,
    queries: list[QueryRow],
    stats: RunStats,
    candidates_out: Path | None,
    mode: str,
    variant: str = DEFAULT_VARIANT,
) -> list[dict[str, Any]]:
    """Gazetteer -> index -> predictions. May raise; :func:`run` guards it."""
    records = load_gazetteer_with_backup(input_dir)
    stats.n_gazetteer = len(records)
    stats.centre = city_centre(records)
    log.info("gazetteer: %d usable records; fallback centre %.6f, %.6f", len(records), *stats.centre)

    t1 = time.perf_counter()
    retriever: PureRetriever | None = None
    if mode in ("pure", "hybrid"):
        try:
            retriever = PureRetriever.build(records, variant=variant)
        except Exception:  # noqa: BLE001 - degrade to the BM25 baseline before the all-centre fallback
            log.exception("pure index could not be built; falling back to the BM25 baseline ranker")
            retriever = None
    if retriever is not None:
        stats.index_seconds = time.perf_counter() - t1
        log.info(
            "indexed %d records (BM25F %d terms) in %.2f s",
            len(records),
            retriever.bm25.n_terms,
            stats.index_seconds,
        )
        t2 = time.perf_counter()
        uniq = dedupe_queries(queries, RunStats())
        found = _pure_search(retriever, uniq)

        def pure_locate(text: str) -> dict[str, Any] | None:
            res = found.get(text)
            if res is None:  # cannot happen for a text taken from the deduplicated queries
                res = retriever.search_batch([text], CANDIDATES_K)[0]
            if isinstance(res, Exception):
                raise res
            return retriever.records[res[0].index] if res else None

        resolver = None
        chosen: dict[str, Any] | None = None
        if mode == "hybrid":
            # the pure ranking is complete: store it as a provisional, contract-valid answer, so that a run
            # killed during the (slower) hybrid pass still leaves a full predictions file
            _write_provisional(
                output_dir,
                lambda: build_predictions(queries, pure_locate, stats.centre, RunStats()),
                stats.centre,
            )
            resolver = _build_hybrid(records, retriever, input_dir, stats)
            if resolver is not None:
                chosen = _hybrid_resolve(resolver, uniq, stats)

        def locate(text: str) -> dict[str, Any] | None:
            if chosen is not None:
                hres = chosen.get(text)
                if hres is not None and not isinstance(hres, Exception):
                    return hres.as_record()
                stats.n_hybrid_fallback += 1  # a hybrid failure for this query: the pure ranking answers
            return pure_locate(text)

        rows = build_predictions(queries, locate, stats.centre, stats)
        stats.predict_seconds = time.perf_counter() - t2
        if candidates_out is not None:
            _write_candidates(candidates_out, _pure_candidate_rows(retriever, uniq, found, chosen))
        return rows

    model = Bm25Baseline(records)
    stats.index_seconds = time.perf_counter() - t1
    log.info("indexed %d records, %d terms in %.2f s", len(records), model.index.n_terms, stats.index_seconds)

    t2 = time.perf_counter()
    rows = build_predictions(queries, model.predict, stats.centre, stats)
    stats.predict_seconds = time.perf_counter() - t2
    if candidates_out is not None:
        _write_candidates(candidates_out, _candidate_rows(model, dedupe_queries(queries, RunStats())))
    return rows


def run(
    input_dir: Path,
    output_dir: Path,
    mode: str = DEFAULT_MODE,
    candidates_out: Path | None = None,
    variant: str = DEFAULT_VARIANT,
) -> RunStats:
    """Full pipeline. Always writes ``<output_dir>/predictions.jsonl`` (empty only if no id could be read).

    Whatever fails (gazetteer, index, prediction; ``Exception`` includes ``MemoryError`` and
    ``RecursionError``), every query id that could be read still gets a fallback row.
    Raises ``NotImplementedError`` for modes that are not implemented, before touching any file.
    """
    if mode not in IMPLEMENTED_MODES:
        raise NotImplementedError(f"mode {mode!r} is not implemented yet (available: {IMPLEMENTED_MODES})")
    t0 = time.perf_counter()
    stats = RunStats()

    queries_path = input_dir / QUERIES_NAME
    queries: list[QueryRow] = []
    try:
        for q in iter_queries(queries_path):
            queries.append(q)
    except Exception as exc:  # noqa: BLE001 - keep the ids recovered so far
        stats.queries_error = f"{type(exc).__name__}: {exc}"
        log.error(
            "reading %s failed: %s; continuing with the %d queries read", queries_path, exc, len(queries)
        )

    # a complete file of centre rows exists before anything slow starts (a timeout or OOM kill still scores)
    _write_provisional(
        output_dir,
        lambda: build_predictions(queries, lambda _t: None, FALLBACK_CONSTANT, RunStats()),
        FALLBACK_CONSTANT,
    )
    rows: list[dict[str, Any]] | None = None
    try:
        rows = _predict_all(input_dir, output_dir, queries, stats, candidates_out, mode, variant)
    except Exception as exc:  # noqa: BLE001 - last resort, see docstring
        stats.fatal_error = f"{type(exc).__name__}: {exc}"
        log.exception("FATAL in gazetteer/index/prediction (%s): writing fallback rows for every query", exc)
    if rows is None:
        rows = build_predictions(queries, lambda _t: None, stats.centre, stats)

    rows = check_contract(rows, stats.centre, stats)
    out_path = output_dir / PREDICTIONS_NAME
    try:
        write_jsonl(out_path, rows, skip_bad_rows=True)
        stats.output_ok = True
    except Exception as exc:  # noqa: BLE001 - a provisional file written earlier may still be in place
        stats.output_error = f"{type(exc).__name__}: {exc}"
        stats.output_ok = _complete_file(out_path, len(rows))
        if stats.output_ok:
            log.error(
                "could not write the final predictions (%s); the provisional file stays", stats.output_error
            )
        else:
            log.error(
                "could not write the final predictions (%s) and NO complete predictions file exists at %s",
                stats.output_error,
                out_path,
            )
    stats.n_output = len(rows)

    stats.total_seconds = time.perf_counter() - t0
    per_q = 1000.0 * stats.predict_seconds / max(1, stats.n_output)
    log.info(
        "done%s: %d predictions (%d duplicates dropped; fallback: %d empty, %d no-match, %d error, "
        "%d hybrid; %d contract repairs) in %.2f s total (index %.2f s, %.3f ms/query)",
        "" if stats.output_ok else " (OUTPUT FILE MISSING OR INCOMPLETE)",
        stats.n_output,
        stats.n_duplicates,
        stats.n_fallback_empty,
        stats.n_fallback_nomatch,
        stats.n_fallback_error,
        stats.n_hybrid_fallback,
        stats.n_contract_repairs,
        stats.total_seconds,
        stats.index_seconds,
        per_q,
    )
    return stats


def env_mode() -> str:
    """The mode from ``$GEOLOC_MODE`` (how the image picks pure or hybrid); invalid or unset: the default."""
    raw = os.environ.get(MODE_ENV, "").strip().lower()
    if not raw:
        return DEFAULT_MODE
    if raw not in MODES:
        log.error("%s=%r is not one of %s; using %s", MODE_ENV, raw, ", ".join(MODES), DEFAULT_MODE)
        return DEFAULT_MODE
    return raw


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m geoloc.predict", description=__doc__.split("\n\n")[0])
    ap.add_argument("--input", default=os.environ.get("GEOLOC_INPUT", DEFAULT_INPUT), help="input directory")
    ap.add_argument(
        "--output", default=os.environ.get("GEOLOC_OUTPUT", DEFAULT_OUTPUT), help="output directory"
    )
    ap.add_argument(
        "--mode",
        choices=MODES,
        default=None,
        help=f"default: ${MODE_ENV} if set (an invalid value is logged and ignored), else {DEFAULT_MODE}",
    )
    ap.add_argument(
        "--candidates-out",
        default=None,
        help=f"optional: write the top-{CANDIDATES_K} candidates per query (jsonl) for recall@k",
    )
    ap.add_argument(
        "--variant",
        choices=sorted(LADDER),
        default=DEFAULT_VARIANT,
        help="experiment switch for pure and hybrid: ablation ladder step A-D (default D = production)",
    )
    args = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.mode is None:
        args.mode = env_mode()
    if args.mode not in IMPLEMENTED_MODES:
        ap.error(f"mode {args.mode!r} is not implemented yet (available: {', '.join(IMPLEMENTED_MODES)})")
    input_dir, output_dir = Path(args.input), Path(args.output)
    cand = Path(args.candidates_out) if args.candidates_out else None
    stats = run(input_dir, output_dir, args.mode, cand, args.variant)
    # Exit status 1 if there was no queries file (an empty predictions file is still written) or if no
    # complete predictions file could be written, so a harness never mistakes a lost output for success.
    return 0 if (input_dir / QUERIES_NAME).is_file() and stats.output_ok else 1


if __name__ == "__main__":
    sys.exit(main())
