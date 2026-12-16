"""Official competition metric (Predlog.md §5) plus breakdowns.

    s(d) = 1                        if d <= 50 m
         = 1 - (d - 50) / 950       if 50 m < d < 1000 m
         = 0                        if d >= 1000 m

``d`` is the Haversine distance in metres between predicted and true points. The final score is the mean
of ``s`` over **all ids in the answer key**. A key id with no prediction line, or with invalid coordinates,
scores 0.

Conventions where the spec is silent (all deliberately strict, so our harness never overestimates):
- Coordinates must be JSON numbers (int/float, not bool, not strings), finite, lat in [-90, 90] and
  lon in [-180, 180].
- Ids are matched on their exact JSON value: ``"7"`` does not match ``7`` and ``"1"`` does not match ``1.0``.
  Predictions whose id only matches a key id after ``str()`` coercion count as missing and are reported in
  ``n_id_type_mismatch`` (this catches a predict.py that changes id types).
- A prediction id that appears more than once violates "exactly one line per id" and scores 0 for that id.
- Prediction ids that are not in the key are ignored (counted in ``n_extra``).
- For missing/invalid predictions, d is taken as +inf (so they count against Acc@k and the median).
  ``per_query`` rows therefore may hold ``inf``; map it to ``None`` before writing JSON.
- Key rows without ``ktype`` count in the overall score but in no per-K row.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from geoloc.geo import as_finite_float, haversine_m, is_valid_coord

FULL_CREDIT_M: float = 50.0
ZERO_CREDIT_M: float = 1000.0
ACC_THRESHOLDS_M: tuple[int, ...] = (50, 100, 500)


def score_from_distance(d: float) -> float:
    """Per-query score s(d) from Predlog.md §5.

    ``d`` may be any real number type (Python or numpy). ``+inf`` scores 0. Inputs that cannot be a distance
    (None, NaN, negative values, non-numbers) also score 0.
    """
    f = as_finite_float(d)
    if f is None or f < 0:
        return 0.0
    d = f
    if d <= FULL_CREDIT_M:
        return 1.0
    if d >= ZERO_CREDIT_M:
        return 0.0
    return 1.0 - (d - FULL_CREDIT_M) / (ZERO_CREDIT_M - FULL_CREDIT_M)


@dataclass
class SliceStats:
    """Aggregate metrics over one group of queries."""

    n: int
    score: float
    acc: dict[int, float]
    median_d: float

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"n": self.n, "score": self.score, "median_d": self.median_d}
        for t, v in self.acc.items():
            out[f"acc@{t}"] = v
        return out


@dataclass
class EvalResult:
    """Full evaluation output."""

    overall: SliceStats
    by_ktype: dict[str, SliceStats]
    by_group: dict[str, dict[str, SliceStats]] = field(default_factory=dict)
    n_missing: int = 0
    n_invalid: int = 0
    n_duplicate: int = 0
    n_extra: int = 0
    n_id_type_mismatch: int = 0
    per_query: list[dict[str, Any]] = field(default_factory=list)


def _slice(distances: list[float], scores: list[float]) -> SliceStats:
    n = len(scores)
    if n == 0:
        return SliceStats(n=0, score=0.0, acc={t: 0.0 for t in ACC_THRESHOLDS_M}, median_d=math.inf)
    acc = {t: sum(1 for d in distances if d <= t) / n for t in ACC_THRESHOLDS_M}
    return SliceStats(n=n, score=sum(scores) / n, acc=acc, median_d=statistics.median(distances))


def _id_key(val: Any) -> str:
    """Exact-JSON-value identity for ids (distinguishes "7" from 7 and 1 from 1.0)."""
    return json.dumps(val, ensure_ascii=False, sort_keys=True)


def evaluate(
    predictions: Iterable[dict[str, Any]],
    key: Iterable[dict[str, Any]],
    *,
    group_fields: tuple[str, ...] = (),
) -> EvalResult:
    """Score predictions against an answer key.

    ``key`` rows need ``id``, ``lat``, ``lon`` and optionally ``ktype`` (K1..K7) plus any ``group_fields``
    (e.g. ``"municipality"``, ``"slice"``) used for extra breakdowns.
    Raises ``ValueError`` on a malformed key.
    """
    key_rows = list(key)
    for r in key_rows:
        if not isinstance(r, dict) or "id" not in r:
            raise ValueError(f"answer key row without an id: {r!r}")
    key_ids = [_id_key(r["id"]) for r in key_rows]
    dup_key = [i for i, c in Counter(key_ids).items() if c > 1]
    if dup_key:
        raise ValueError(f"answer key has duplicate ids, e.g. {sorted(dup_key)[:5]}")
    for r in key_rows:
        if not is_valid_coord(r.get("lat"), r.get("lon")):
            raise ValueError(f"answer key id {r['id']!r} has invalid coordinates")

    pred_rows = [p for p in predictions if isinstance(p, dict) and "id" in p]
    pred_count = Counter(_id_key(p["id"]) for p in pred_rows)
    pred_by_id: dict[str, dict[str, Any]] = {}
    for p in pred_rows:
        pred_by_id.setdefault(_id_key(p["id"]), p)
    key_id_set = set(key_ids)
    key_str_set = {str(r["id"]) for r in key_rows}
    extra_ids = {i for i in pred_count if i not in key_id_set}
    n_extra = len(extra_ids)
    n_id_type_mismatch = sum(
        1 for p in pred_rows if _id_key(p["id"]) in extra_ids and str(p["id"]) in key_str_set
    )

    n_missing = n_invalid = n_duplicate = 0
    distances: list[float] = []
    scores: list[float] = []
    per_query: list[dict[str, Any]] = []
    for r, qid in zip(key_rows, key_ids, strict=True):
        status = "ok"
        d = math.inf
        p = pred_by_id.get(qid)
        if p is None:
            status = "missing"
            n_missing += 1
        elif pred_count[qid] > 1:
            status = "duplicate"
            n_duplicate += 1
        elif not is_valid_coord(p.get("lat"), p.get("lon")):
            status = "invalid"
            n_invalid += 1
        else:
            d = haversine_m(float(r["lat"]), float(r["lon"]), float(p["lat"]), float(p["lon"]))
        s = score_from_distance(d) if status == "ok" else 0.0
        distances.append(d)
        scores.append(s)
        row = {"id": r["id"], "d": d, "s": s, "status": status, "ktype": r.get("ktype")}
        for g in group_fields:
            row[g] = r.get(g)
        per_query.append(row)

    by_k: dict[str, tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
    for q in per_query:
        if q["ktype"] is not None:
            ds, ss = by_k[str(q["ktype"])]
            ds.append(q["d"])
            ss.append(q["s"])
    by_group: dict[str, dict[str, SliceStats]] = {}
    for g in group_fields:
        buckets: dict[str, tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
        for q in per_query:
            ds, ss = buckets[str(q[g])]
            ds.append(q["d"])
            ss.append(q["s"])
        by_group[g] = {k: _slice(*buckets[k]) for k in sorted(buckets)}

    return EvalResult(
        overall=_slice(distances, scores),
        by_ktype={k: _slice(*by_k[k]) for k in sorted(by_k)},
        by_group=by_group,
        n_missing=n_missing,
        n_invalid=n_invalid,
        n_duplicate=n_duplicate,
        n_extra=n_extra,
        n_id_type_mismatch=n_id_type_mismatch,
        per_query=per_query,
    )


def _fmt_d(d: float) -> str:
    return "inf" if math.isinf(d) else f"{d:.1f}"


def format_markdown(result: EvalResult, title: str = "Evaluation") -> str:
    """Render an EvalResult as a markdown table (overall, per K, per group)."""
    acc_cols = " | ".join(f"Acc@{t}" for t in ACC_THRESHOLDS_M)
    sep = "|---" * (4 + len(ACC_THRESHOLDS_M)) + "|"
    head = f"| slice | n | score | {acc_cols} | median d (m) |\n{sep}"

    def row(name: str, s: SliceStats) -> str:
        accs = " | ".join(f"{s.acc[t]:.3f}" for t in ACC_THRESHOLDS_M)
        return f"| {name} | {s.n} | {s.score:.4f} | {accs} | {_fmt_d(s.median_d)} |"

    lines = [f"### {title}", "", head, row("**overall**", result.overall)]
    lines += [row(k, s) for k, s in result.by_ktype.items()]
    for g, groups in result.by_group.items():
        lines += [row(f"{g}={k}", s) for k, s in groups.items()]
    lines += [
        "",
        f"missing={result.n_missing} invalid={result.n_invalid} duplicate={result.n_duplicate} "
        f"extra={result.n_extra} id_type_mismatch={result.n_id_type_mismatch}",
    ]
    return "\n".join(lines)
