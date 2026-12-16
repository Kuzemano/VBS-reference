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


def format_markdown(
    result: EvalResult, title: str = "Evaluation", groups: Iterable[str] | None = None
) -> str:
    """Render an EvalResult as a markdown table (overall, per K, per group; ``groups`` filters the groups)."""
    acc_cols = " | ".join(f"Acc@{t}" for t in ACC_THRESHOLDS_M)
    sep = "|---" * (4 + len(ACC_THRESHOLDS_M)) + "|"
    head = f"| slice | n | score | {acc_cols} | median d (m) |\n{sep}"

    def row(name: str, s: SliceStats) -> str:
        accs = " | ".join(f"{s.acc[t]:.3f}" for t in ACC_THRESHOLDS_M)
        return f"| {name} | {s.n} | {s.score:.4f} | {accs} | {_fmt_d(s.median_d)} |"

    lines = [f"### {title}", "", head, row("**overall**", result.overall)]
    lines += [row(k, s) for k, s in result.by_ktype.items()]
    show = set(result.by_group) if groups is None else set(groups)
    for g, buckets in result.by_group.items():
        if g in show:
            lines += [row(f"{g}={k}", s) for k, s in buckets.items()]
    lines += [
        "",
        f"missing={result.n_missing} invalid={result.n_invalid} duplicate={result.n_duplicate} "
        f"extra={result.n_extra} id_type_mismatch={result.n_id_type_mismatch}",
    ]
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------
# Candidate recall@k (retrieval quality, independent of the final pick)
# ----------------------------------------------------------------------------------------------
RECALL_KS: tuple[int, ...] = (1, 10, 50)
RECALL_HIT_RADIUS_M: float = 50.0  # a candidate this close to the target counts as a hit (full-credit radius)


def candidate_hit_rank(
    target: dict[str, Any], candidates: Iterable[dict[str, Any]], radius_m: float = RECALL_HIT_RADIUS_M
) -> int | None:
    """1-based rank of the first candidate that is the target object or lies within ``radius_m`` of it.

    A candidate is a hit if its ``osm_id`` equals the target's ``osm_id`` (when the target has one), or if
    both have valid coordinates and the Haversine distance is ``<= radius_m``. ``None`` if no candidate hits.
    """
    t_osm = target.get("osm_id")
    t_ok = is_valid_coord(target.get("lat"), target.get("lon"))
    for rank, c in enumerate(candidates, start=1):
        if not isinstance(c, dict):
            continue
        if isinstance(t_osm, str) and t_osm and c.get("osm_id") == t_osm:
            return rank
        if (
            t_ok
            and is_valid_coord(c.get("lat"), c.get("lon"))
            and haversine_m(float(target["lat"]), float(target["lon"]), float(c["lat"]), float(c["lon"]))
            <= radius_m
        ):
            return rank
    return None


@dataclass
class RecallSlice:
    n: int
    recall: dict[int, float]


@dataclass
class RecallResult:
    overall: RecallSlice
    by_ktype: dict[str, RecallSlice]
    by_group: dict[str, dict[str, RecallSlice]] = field(default_factory=dict)
    n_no_candidates: int = 0  # key ids with no candidates line (counted as misses)
    ranks: list[int | None] = field(default_factory=list)  # per key row, key order


def _recall_slice(ranks: list[int | None], ks: tuple[int, ...]) -> RecallSlice:
    n = len(ranks)
    if n == 0:
        return RecallSlice(0, {k: 0.0 for k in ks})
    return RecallSlice(n, {k: sum(1 for r in ranks if r is not None and r <= k) / n for k in ks})


def compute_recall(
    candidates: Iterable[dict[str, Any]],
    key: Iterable[dict[str, Any]],
    *,
    ks: tuple[int, ...] = RECALL_KS,
    group_fields: tuple[str, ...] = (),
) -> RecallResult:
    """Recall@k over the answer key; ``candidates`` rows: ``{"id", "candidates": [{osm_id, lat, lon}, ..]}``.

    Candidate order is the rank. Key ids with no candidates line count as misses (``n_no_candidates``);
    only the first candidates line per id is used. Ids match on their exact JSON value, like :func:`evaluate`.
    """
    cand_by_id: dict[str, list[dict[str, Any]]] = {}
    for c in candidates:
        if isinstance(c, dict) and "id" in c and isinstance(c.get("candidates"), list):
            cand_by_id.setdefault(_id_key(c["id"]), c["candidates"])
    key_rows = list(key)
    ranks: list[int | None] = []
    n_missing = 0
    for r in key_rows:
        cs = cand_by_id.get(_id_key(r["id"]))
        if cs is None:
            n_missing += 1
            ranks.append(None)
        else:
            ranks.append(candidate_hit_rank(r, cs))
    by_k: dict[str, list[int | None]] = defaultdict(list)
    for r, rk in zip(key_rows, ranks, strict=True):
        if r.get("ktype") is not None:
            by_k[str(r["ktype"])].append(rk)
    by_group: dict[str, dict[str, RecallSlice]] = {}
    for g in group_fields:
        buckets: dict[str, list[int | None]] = defaultdict(list)
        for r, rk in zip(key_rows, ranks, strict=True):
            buckets[str(r.get(g))].append(rk)
        by_group[g] = {k: _recall_slice(buckets[k], ks) for k in sorted(buckets)}
    return RecallResult(
        overall=_recall_slice(ranks, ks),
        by_ktype={k: _recall_slice(by_k[k], ks) for k in sorted(by_k)},
        by_group=by_group,
        n_no_candidates=n_missing,
        ranks=ranks,
    )


def format_recall_markdown(
    result: RecallResult, title: str = "Candidate recall", groups: Iterable[str] | None = None
) -> str:
    """Markdown table of recall@k (overall, per K, per group; ``groups`` filters which groups are shown)."""
    ks = tuple(result.overall.recall)
    head = "| slice | n | " + " | ".join(f"R@{k}" for k in ks) + " |\n" + "|---" * (2 + len(ks)) + "|"

    def row(name: str, s: RecallSlice) -> str:
        return f"| {name} | {s.n} | " + " | ".join(f"{s.recall[k]:.4f}" for k in ks) + " |"

    show = set(result.by_group) if groups is None else set(groups)
    lines = [f"### {title}", "", head, row("**overall**", result.overall)]
    lines += [row(k, s) for k, s in result.by_ktype.items()]
    for g, buckets in result.by_group.items():
        if g in show:
            lines += [row(f"{g}={k}", s) for k, s in buckets.items()]
    lines += ["", f"key ids without a candidates line: {result.n_no_candidates}"]
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------
# EXPERIMENTS.md entry (template in experiments/EXPERIMENTS.md)
# ----------------------------------------------------------------------------------------------
def format_experiment_entry(
    result: EvalResult,
    *,
    name: str,
    commit: str,
    config: str,
    date: str,
    key_sha256: str,
    pred_sha256: str,
    mode: str = "baseline",
    command: str = "",
    recall: RecallResult | None = None,
    runtime_s: float | None = None,
    n_queries: int | None = None,
    notes: str = "",
) -> str:
    """Markdown entry in the EXPERIMENTS.md template format (starts and ends with a blank line)."""
    o = result.overall
    per_k = " ".join(f"{k}={s.score:.4f} (n={s.n})" for k, s in result.by_ktype.items()) or "n/a"
    sl = result.by_group.get("slice")
    slice_txt = "; ".join(f"{k}={s.score:.4f} (n={s.n})" for k, s in sl.items()) if sl else "n/a"
    if recall is not None:
        rec_txt = " / ".join(f"{recall.overall.recall[k]:.4f}" for k in recall.overall.recall)
        ks_txt = "/".join(str(k) for k in recall.overall.recall)
        rec_line = f"- Candidate recall@{ks_txt}: {rec_txt} (n={recall.overall.n})"
        per = " ".join(
            f"{k}=" + "/".join(f"{s.recall[q]:.3f}" for q in s.recall) for k, s in recall.by_ktype.items()
        )
        if per:
            rec_line += f"; per K: {per}"
    else:
        rec_line = "- Candidate recall@1/10/50: not measured"
    n = n_queries if n_queries is not None else o.n
    if runtime_s is not None:
        rt = f"{runtime_s:.2f} s total, {1000.0 * runtime_s / max(1, n):.3f} ms/query (n={n})"
    else:
        rt = "not measured"
    lines = [
        "",
        f"### {date} {name}",
        f"- Commit: {commit}   Mode: {mode}   Config: {config}",
        f"- Command: {command or 'n/a'}",
        f"- Files: key sha256 {key_sha256}; predictions sha256 {pred_sha256}",
        f"- Dev overall: score={o.score:.4f}  Acc@50={o.acc[50]:.3f}  Acc@100={o.acc[100]:.3f}  "
        f"Acc@500={o.acc[500]:.3f}  median d={_fmt_d(o.median_d)} m  (n={o.n}; missing={result.n_missing} "
        f"invalid={result.n_invalid} duplicate={result.n_duplicate})",
        f"- Per K: {per_k}",
        f"- Held-out municipality slice: {slice_txt}   Handmade set: n/a",
        rec_line,
        f"- Runtime: {rt}",
        f"- Notes / decision: {notes or 'TODO'}",
        "",
    ]
    return "\n".join(lines)
