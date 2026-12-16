"""JSONL I/O (always UTF-8) and the gazetteer record schema from Predlog.md §3.1."""

from __future__ import annotations

import json
import logging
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


def iter_jsonl(path: str | Path, *, strict: bool = False) -> Iterator[dict[str, Any]]:
    """Yield one dict per non-empty line of a UTF-8 JSONL file.

    With ``strict=False`` (default) malformed lines and non-object values are logged and skipped,
    so one bad line can never break a whole run. With ``strict=True`` they raise ``ValueError``.
    A UTF-8 BOM at the start of the file is tolerated.
    """
    with open(path, encoding="utf-8-sig") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                if strict:
                    raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
                log.warning("%s:%d: skipping invalid JSON line", path, lineno)
                continue
            if not isinstance(obj, dict):
                if strict:
                    raise ValueError(f"{path}:{lineno}: expected a JSON object, got {type(obj).__name__}")
                log.warning("%s:%d: skipping non-object JSON line", path, lineno)
                continue
            yield obj


def read_jsonl(path: str | Path, *, strict: bool = False) -> list[dict[str, Any]]:
    """Read a whole UTF-8 JSONL file into a list (see :func:`iter_jsonl`)."""
    return list(iter_jsonl(path, strict=strict))


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> int:
    """Write rows as UTF-8 JSONL with ``ensure_ascii=False`` and ``\\n`` line endings. Returns the row count.

    Parent directories are created. Key order is preserved as given (callers control determinism).
    Raises ``ValueError`` if a row contains NaN or infinity (not valid JSON).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            # allow_nan=False: NaN/Infinity are not valid JSON and must never reach an output file.
            fh.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(", ", ": ")))
            fh.write("\n")
            n += 1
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
