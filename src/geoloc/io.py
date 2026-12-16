"""JSONL I/O (always UTF-8) and the gazetteer record schema from Predlog.md §3.1."""

from __future__ import annotations

import gzip
import json
import logging
import os
import shutil
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from geoloc.geo import as_finite_float

log = logging.getLogger(__name__)

# Name keys present in every gazetteer record's "names" dict (Predlog.md §3.1).
NAME_KEYS: tuple[str, ...] = ("name", "name:sq", "name:en", "old_name", "alt_name")

# Top-level keys of a gazetteer record (Predlog.md §3.1). Extra keys (e.g. "tags") are allowed.
GAZETTEER_KEYS: tuple[str, ...] = (
    "osm_id",
    "kind",
    "names",
    "street",
    "housenumber",
    "postcode",
    "settlement",
    "municipality",
    "lat",
    "lon",
)

GAZETTEER_KINDS: frozenset[str] = frozenset({"address", "poi", "street", "place"})


def clean_line(raw: str) -> str:
    """Strip whitespace (incl. NBSP, form feed) and any U+FEFF byte-order marks from both ends of a line."""
    while True:
        out = raw.strip().strip("\ufeff")
        if out == raw:
            return out
        raw = out


_LOG_FIRST_N = 5  # per-reason warnings logged individually; the rest are only counted


def iter_jsonl(
    path: str | Path, *, strict: bool = False, stats: dict[str, int] | None = None
) -> Iterator[dict[str, Any]]:
    """Yield one dict per non-empty line of a UTF-8 JSONL file.

    With ``strict=False`` (default) malformed lines, non-object values, undecodable bytes (replaced by
    U+FFFD) and absurdly deep or large JSON (``RecursionError``/``ValueError``) are logged and skipped, so
    one bad line can never break a whole run. With ``strict=True`` bad JSON, non-objects and bad bytes
    raise ``ValueError``.
    Lines end at ``\\n``, ``\\r\\n`` or ``\\r``. A UTF-8 BOM at the start of the file, and a U+FEFF or
    whitespace at the edges of any line, are tolerated.

    If ``stats`` is given it is updated with the counters ``lines`` (non-empty), ``blank``, ``invalid_json``,
    ``non_object`` and ``yielded``.
    """
    st = stats if stats is not None else {}
    for k in ("lines", "blank", "invalid_json", "non_object", "yielded"):
        st.setdefault(k, 0)
    opener = gzip.open if str(path).endswith(".gz") else open  # a compressed gazetteer is read as is
    with opener(path, "rt", encoding="utf-8-sig", errors="strict" if strict else "replace") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = clean_line(raw)
            if not line:
                st["blank"] += 1
                continue
            st["lines"] += 1
            try:
                obj = json.loads(line)
            except (ValueError, RecursionError) as exc:  # JSONDecodeError is a ValueError
                if strict:
                    raise ValueError(f"{path}:{lineno}: invalid JSON: {type(exc).__name__}: {exc}") from exc
                st["invalid_json"] += 1
                if st["invalid_json"] <= _LOG_FIRST_N:
                    log.warning("%s:%d: skipping invalid JSON line (%s)", path, lineno, type(exc).__name__)
                continue
            if not isinstance(obj, dict):
                if strict:
                    raise ValueError(f"{path}:{lineno}: expected a JSON object, got {type(obj).__name__}")
                st["non_object"] += 1
                if st["non_object"] <= _LOG_FIRST_N:
                    log.warning("%s:%d: skipping non-object JSON line", path, lineno)
                continue
            st["yielded"] += 1
            yield obj


def read_jsonl(path: str | Path, *, strict: bool = False) -> list[dict[str, Any]]:
    """Read a whole UTF-8 JSONL file into a list (see :func:`iter_jsonl`)."""
    return list(iter_jsonl(path, strict=strict))


def _dumps_row(row: dict[str, Any]) -> str:
    """One JSON line that is guaranteed to encode as UTF-8.

    ``ensure_ascii=False`` keeps Cyrillic readable, but an escaped lone surrogate in a value (``"q\\ud800x"``)
    would be emitted raw and fail at encoding time; such a row is written with ``ensure_ascii=True`` instead,
    which round-trips the exact string. NaN / infinity raise ``ValueError`` (not valid JSON).
    """
    # allow_nan=False: NaN/Infinity are not valid JSON and must never reach an output file.
    text = json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(", ", ": "))
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(", ", ": "))
    return text


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]], *, skip_bad_rows: bool = False) -> int:
    """Write rows as UTF-8 JSONL with ``ensure_ascii=False`` and ``\\n`` line endings. Returns the row count.

    Parent directories are created. Key order is preserved as given (callers control determinism).
    The file is written to ``<path>.tmp`` and moved over ``path`` with ``os.replace`` only when complete, so a
    failure part-way leaves a previous file intact (and no half-written one). If the rename itself is refused
    (e.g. a single bind-mounted file), the finished file is copied over ``path`` in place. A row that cannot
    be serialised raises ``ValueError`` (NaN, infinity), or is logged and dropped if ``skip_bad_rows``.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    n = 0
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                try:
                    line = _dumps_row(row)
                except (ValueError, TypeError, RecursionError) as exc:
                    if not skip_bad_rows:
                        raise
                    log.error(
                        "dropping a row that cannot be written as JSON (%s: %s)", type(exc).__name__, exc
                    )
                    continue
                fh.write(line)
                fh.write("\n")
                n += 1
        try:
            os.replace(tmp, path)
        except OSError as exc:
            # The rename can be refused although writing works: a single file bind-mounted at ``path``
            # (EBUSY), a file held open by another process, some network/overlay filesystems. Copy the
            # finished file over ``path`` in place instead, so a safety feature never costs the output.
            log.warning("could not rename %s over %s (%s); copying it in place instead", tmp, path, exc)
            shutil.copyfile(tmp, path)
            tmp.unlink(missing_ok=True)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return n


def validate_gazetteer_record(rec: dict[str, Any]) -> list[str]:
    """Return a list of schema problems for one gazetteer record (empty list = valid)."""
    problems: list[str] = []
    for key in GAZETTEER_KEYS:
        if key not in rec:
            problems.append(f"missing key {key!r}")
    if rec.get("kind") not in GAZETTEER_KINDS:
        problems.append(f"bad kind {rec.get('kind')!r}")
    names = rec.get("names")
    if not isinstance(names, dict):
        problems.append("names is not an object")
    else:
        for key in NAME_KEYS:
            if key not in names:
                problems.append(f"names missing {key!r}")
    hn = rec.get("housenumber")
    if hn is not None and not isinstance(hn, str):
        problems.append("housenumber must be a string or null")
    for key, lo, hi in (("lat", -90.0, 90.0), ("lon", -180.0, 180.0)):
        val = rec.get(key)
        f = as_finite_float(val)
        if f is None or not (lo <= f <= hi):
            problems.append(f"bad {key} {val!r}")
    return problems
