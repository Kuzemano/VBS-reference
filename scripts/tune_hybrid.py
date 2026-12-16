"""Regenerate the train-derived tuning sets and rerun the hybrid sweeps behind ``reports/p5_tuning.md``.

    python -m scripts.tune_hybrid --prepare        # build data/queries/tuning/ and missnum_train
    python -m scripts.tune_hybrid --sweep all [--out reports/p5_tuning_sweeps.md]
    python -m scripts.tune_hybrid --sweep radius,margin    # a subset (see SWEEPS)

Tuning sets (train only; dev, stress and the dev ``missnum`` slice are never read):

=============  =====================================================================  =======
``train3k``    ``random.Random(11).sample(train queries, 3000)``                     3000
``train_K5``   ``random.Random(12).sample(train queries, 3000)`` filtered to K5      ~508
``train_stress`` ``scripts.make_stress`` on train (seed 20261217), then
               ``random.Random(21).sample(., 2500)``                                  2500
``missnum_train`` ``scripts.make_missing_number`` (train, seed 20261217, n=600)       600
=============  =====================================================================  =======

Every sweep varies one constant of :class:`geoloc.hybrid.HybridConfig` (or ``geoloc.kg.STREET_GAP_M``) around
the defaults and prints mean ``s`` per tuning set. Everything is deterministic; a full run takes about 30
minutes.
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from geoloc.geo import haversine_m, score_from_distance
from geoloc.io import read_jsonl

QUERIES = Path("data/queries")
TUNING = QUERIES / "tuning"
GAZETTEER = Path("data/processed/gazetteer.jsonl")
STRESS_SEED = 20261217

# name -> (queries, key, gazetteer, sample size, sample seed, K types or None)
SETS: dict[str, tuple[Path, Path, Path, int | None, int, tuple[str, ...] | None]] = {
    "train3k": (QUERIES / "train.jsonl", QUERIES / "train_key.jsonl", GAZETTEER, 3000, 11, None),
    "train_K5": (QUERIES / "train.jsonl", QUERIES / "train_key.jsonl", GAZETTEER, 3000, 12, ("K5",)),
    "train_stress": (TUNING / "stress.jsonl", TUNING / "stress_key.jsonl", GAZETTEER, 2500, 21, None),
    "missnum_train": (
        QUERIES / "missnum_train" / "queries.jsonl",
        QUERIES / "missnum_train" / "key.jsonl",
        QUERIES / "missnum_train" / "gazetteer" / "gazetteer.jsonl",
        None,
        0,
        None,
    ),
}

ALL = ("train3k", "train_K5", "train_stress", "missnum_train")
# sweep name -> (title, tuning sets, [(label, HybridConfig overrides, kg.STREET_GAP_M or None)])
SWEEPS: dict[str, tuple[str, tuple[str, ...], list[tuple[str, dict[str, Any], float | None]]]] = {
    "defaults": ("Final defaults (no variation)", ALL, []),
    "radius": (
        "Landmark radius (m), medoid vs nearest vs landmark point only",
        ("train_K5",),
        [
            (f"{r} {pol}", {"landmark_radius_m": float(r), "landmark_policy": pol}, None)
            for r in (80, 100, 125, 150, 175, 200, 250, 400)
            for pol in ("medoid", "nearest")
        ]
        + [("landmark point only", {"landmark_policy": "landmark"}, None)],
    ),
    "margin": (
        "Street margin",
        ("train3k", "train_stress", "missnum_train"),
        [(f"{m}", {"street_margin": m}, None) for m in (0.15, 0.3, 0.45, 0.6)],
    ),
    "tie_eps": (
        "Near-tie epsilon (and ties off)",
        ("train3k", "train_stress", "missnum_train"),
        [(f"{e}", {"tie_eps": e}, None) for e in (0.02, 0.05, 0.1)]
        + [("ties off", {"use_ties": False}, None)],
    ),
    "tie_gap": (
        "Tie chain gap",
        ("train3k", "train_stress", "missnum_train"),
        [(f"{g}", {"tie_gap": g}, None) for g in (0.0, 0.01, 0.02, 0.04)],
    ),
    "gap": (
        "Street entity gap (m)",
        ("train3k", "train_K5", "missnum_train"),
        [(f"{g:.0f}", {}, g) for g in (500.0, 1000.0, 2000.0)],
    ),
    "place_boost": (
        "Soft place boost (municipality / settlement)",
        ("train3k", "train_stress", "missnum_train"),
        [(f"muni {b}", {"place_boost_muni": b}, None) for b in (0.1, 0.3)]
        + [("settlement 0.1", {"place_boost_settlement": 0.1}, None)],
    ),
    "place_margin": (
        "Place margin (settlement record vs same-named school)",
        ("train3k", "train_stress"),
        [(f"{m}", {"place_margin": m}, None) for m in (0.0, 0.15, 0.3, 0.5, 0.8)],
    ),
    "exact_name": (
        "Exact-name street rule",
        ("train3k", "missnum_train"),
        [("off", {"exact_name_streets": False}, None)],
    ),
}


def prepare() -> None:
    """Create the train stress set (``data/queries/tuning``) and ``missnum_train`` when they are missing."""
    from scripts import make_missing_number, make_stress

    if not (TUNING / "stress.jsonl").is_file():
        make_stress.main(
            [
                "--queries", str(QUERIES / "train.jsonl"),
                "--key", str(QUERIES / "train_key.jsonl"),
                "--out-dir", str(TUNING),
                "--seed", str(STRESS_SEED),
            ]
        )  # fmt: skip
    if not (QUERIES / "missnum_train" / "queries.jsonl").is_file():
        make_missing_number.main([])


def load_set(name: str) -> tuple[Path, list[dict[str, Any]], dict[str, dict[str, Any]]]:
    qpath, kpath, gaz, sample, seed, ktypes = SETS[name]
    queries = read_jsonl(qpath)
    keys = {r["id"]: r for r in read_jsonl(kpath)}
    if sample and sample < len(queries):
        queries = random.Random(seed).sample(queries, sample)
    if ktypes:
        queries = [q for q in queries if keys[q["id"]]["ktype"] in ktypes]
    return gaz, queries, keys


class Runner:
    """Builds the retriever, KG and hybrid resolver once per (gazetteer, street gap) and scores configs."""

    def __init__(self) -> None:
        self._built: dict[tuple[Path, float], Any] = {}
        self._sets: dict[str, tuple[Path, list[dict[str, Any]], dict[str, dict[str, Any]]]] = {}

    def resolver(self, gaz: Path, gap: float | None):
        import geoloc.kg as kg_module
        from geoloc.hybrid import HybridResolver
        from geoloc.kg import GazetteerKG
        from geoloc.predict import load_gazetteer
        from geoloc.retrieval.pure import PureRetriever

        gap = kg_module.STREET_GAP_M if gap is None else gap
        key = (gaz, gap)
        if key not in self._built:
            old = kg_module.STREET_GAP_M
            kg_module.STREET_GAP_M = gap
            try:
                records = load_gazetteer(gaz)
                self._built[key] = HybridResolver(
                    records, PureRetriever.build(records), GazetteerKG.build(records)
                )
            finally:
                kg_module.STREET_GAP_M = old
        return self._built[key]

    def score(self, name: str, overrides: dict[str, Any], gap: float | None) -> float:
        if name not in self._sets:
            self._sets[name] = load_set(name)
        gaz, queries, keys = self._sets[name]
        hr = self.resolver(gaz, gap)
        hr = hr.with_config(**overrides) if overrides else hr
        res = hr.resolve_all([q["text"] for q in queries])
        s = []
        for q, r in zip(queries, res, strict=True):
            k = keys[q["id"]]
            lat, lon = hr.centre if isinstance(r, Exception) else (r.lat, r.lon)
            s.append(score_from_distance(haversine_m(lat, lon, k["lat"], k["lon"])))
        return float(np.mean(s))


def run_sweeps(names: list[str], out: Path | None) -> str:
    runner = Runner()
    lines: list[str] = []
    for name in names:
        title, sets, grid = SWEEPS[name]
        lines += [f"### {title}", "", "| setting | " + " | ".join(sets) + " |", "|---|" + "---|" * len(sets)]
        base = [runner.score(s, {}, None) for s in sets]
        lines.append("| defaults | " + " | ".join(f"{b:.4f}" for b in base) + " |")
        for label, overrides, gap in grid:
            t = time.perf_counter()
            vals = [runner.score(s, overrides, gap) for s in sets]
            lines.append(f"| {label} | " + " | ".join(f"{v:.4f}" for v in vals) + " |")
            print(f"{name}: {label}: {vals} ({time.perf_counter() - t:.0f}s)", file=sys.stderr, flush=True)
        lines.append("")
    text = "\n".join(lines)
    if out is not None:
        out.write_text(text + "\n", encoding="utf-8", newline="\n")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prepare", action="store_true", help="build the train stress set and missnum_train")
    ap.add_argument("--sweep", default="", help=f"comma list or 'all': {','.join(SWEEPS)}")
    ap.add_argument("--out", default=None, help="write the markdown tables to this file")
    args = ap.parse_args(argv)
    if args.prepare:
        prepare()
    if args.sweep:
        names = list(SWEEPS) if args.sweep == "all" else args.sweep.split(",")
        sys.stdout.reconfigure(encoding="utf-8")
        print(run_sweeps(names, Path(args.out) if args.out else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
