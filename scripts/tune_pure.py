"""Grid search for the Pure-IR fusion constants on TRAIN samples only (never dev).

    python -m scripts.tune_pure [--out reports/p4_tuning.md] [--n 3000] [--seeds 1 2]

Grid (reports/p4_retrieval_design.md): hn weight {1,2,3} x place weight {.5,1,2} x alias weight {.5,1} x
n-gram weight alpha {.1,.2,.3}; name = street = 1 are tied and fixed. Two independent train samples (one
per seed, ``--n`` queries each) are scored with the official metric on the top-1 candidate. The chosen
configuration is the centre of the flat region: among the configurations whose mean score is within
``--flat-tol`` of the best, the one with the smallest summed grid distance to all the others (ties go to
the first in grid order). The chosen weights are then copied into ``geoloc.retrieval.pure`` as constants.
"""

from __future__ import annotations

import argparse
import itertools
import sys
import time
from pathlib import Path

import numpy as np

from geoloc.io import read_jsonl
from geoloc.normalize import analyze
from geoloc.predict import load_gazetteer
from geoloc.retrieval.bm25f import BM25F
from geoloc.retrieval.fields import build_documents
from geoloc.retrieval.ngram import FieldMaxNGram, ngram_text

HN = (1.0, 2.0, 3.0)
PLACE = (0.5, 1.0, 2.0)
ALIAS = (0.5, 1.0)
ALPHA = (0.1, 0.2, 0.3)
EARTH_R = 6371008.8
CHUNK = 250


def haversine_np(lat1: np.ndarray, lon1: np.ndarray, lat2: float, lon2: float) -> np.ndarray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_R * np.arcsin(np.sqrt(a))


def sample_train(queries: Path, key: Path, n: int, seed: int) -> list[tuple[str, dict]]:
    q = read_jsonl(queries)
    k = {r["id"]: r for r in read_jsonl(key)}
    idx = np.random.RandomState(seed).choice(len(q), size=min(n, len(q)), replace=False)
    return [(q[i]["text"], k[q[i]["id"]]) for i in sorted(idx)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gazetteer", default="data/processed/gazetteer.jsonl")
    ap.add_argument("--queries", default="data/queries/train.jsonl")
    ap.add_argument("--key", default="data/queries/train_key.jsonl")
    ap.add_argument("--out", default="reports/p4_tuning.md")
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--flat-tol", type=float, default=0.002)
    ap.add_argument("--hn", type=float, nargs="+", default=list(HN), help="grid values of the hn weight")
    ap.add_argument(
        "--place", type=float, nargs="+", default=list(PLACE), help="grid values of the place weight"
    )
    ap.add_argument(
        "--alias", type=float, nargs="+", default=list(ALIAS), help="grid values of the alias weight"
    )
    ap.add_argument(
        "--alpha", type=float, nargs="+", default=list(ALPHA), help="grid values of the n-gram weight"
    )
    args = ap.parse_args(argv)
    hn_grid, place_grid, alias_grid, alpha_grid = (
        tuple(v) for v in (args.hn, args.place, args.alias, args.alpha)
    )
    if "dev" in Path(args.queries).name or "dev" in Path(args.key).name:
        ap.error("tuning must use train queries only")

    t0 = time.perf_counter()
    records = load_gazetteer(Path(args.gazetteer))
    docs = build_documents(records)
    lat = np.array([r["lat"] for r in records])
    lon = np.array([r["lon"] for r in records])
    ng_index = FieldMaxNGram({f: docs.field_text(f) for f in ("name", "street", "alias")})
    print(f"gazetteer {len(records)} records, documents + n-gram index in {time.perf_counter() - t0:.1f} s")

    samples = [sample_train(Path(args.queries), Path(args.key), args.n, s) for s in args.seeds]
    toks = [[analyze(t) for t, _ in smp] for smp in samples]
    ng_scores = [
        np.vstack(
            [
                ng_index.score_batch([ngram_text(t) for t in tk[i : i + CHUNK]])
                for i in range(0, len(tk), CHUNK)
            ]
        )
        for tk in toks
    ]

    grid = list(itertools.product(hn_grid, place_grid, alias_grid, alpha_grid))
    results: dict[tuple[float, float, float, float], list[float]] = {g: [0.0] * len(samples) for g in grid}
    for hn, place, alias in itertools.product(hn_grid, place_grid, alias_grid):
        bm25 = BM25F(docs.fields, {"name": 1.0, "street": 1.0, "alias": alias, "hn": hn, "place": place})
        for si, smp in enumerate(samples):
            sums = {a: 0.0 for a in alpha_grid}
            for i in range(0, len(smp), CHUNK):
                bm = bm25.score_batch(toks[si][i : i + CHUNK])
                ng = ng_scores[si][i : i + CHUNK].astype(np.float64)
                mb = bm.max(axis=1, keepdims=True)
                mn = ng.max(axis=1, keepdims=True)
                bmn = np.divide(bm, mb, out=np.zeros_like(bm), where=mb > 0)
                ngn = np.divide(ng, mn, out=np.zeros_like(ng), where=mn > 0)
                for a in alpha_grid:
                    top = np.argmax((1 - a) * bmn + a * ngn, axis=1)  # first maximum = row-order tie-break
                    for j, t in enumerate(top):
                        truth = smp[i + j][1]
                        d = float(haversine_np(lat[t : t + 1], lon[t : t + 1], truth["lat"], truth["lon"])[0])
                        sums[a] += 1.0 if d <= 50 else max(0.0, 1.0 - (d - 50) / 950)
            for a in alpha_grid:
                results[(hn, place, alias, a)][si] = sums[a] / len(smp)
        print(f"  hn={hn} place={place} alias={alias} done ({time.perf_counter() - t0:.0f} s)")

    mean = {g: float(np.mean(v)) for g, v in results.items()}
    best = max(mean.values())
    flat = [g for g in grid if mean[g] >= best - args.flat_tol]
    levels = [hn_grid, place_grid, alias_grid, alpha_grid]

    def pos(g: tuple[float, ...]) -> np.ndarray:
        return np.array([lv.index(x) / max(1, len(lv) - 1) for lv, x in zip(levels, g, strict=True)])

    def spread(g: tuple[float, ...]) -> float:
        return float(sum(np.linalg.norm(pos(g) - pos(h)) for h in flat))

    chosen = min(flat, key=lambda g: (round(spread(g), 9), grid.index(g)))

    lines = [
        "# P4 tuning of the Pure-IR fusion (train samples only)",
        "",
        f"Generated by `python -m scripts.tune_pure`. Samples: {args.n} train queries per seed, "
        f"seeds {args.seeds}; metric = official score of the top-1 candidate. name = street = 1 are tied. "
        "Dev was not used.",
        "",
        f"Best mean score {best:.4f}; flat region = configurations within {args.flat_tol} of the best "
        f"({len(flat)} of {len(grid)}). Chosen (centre of the flat region): "
        f"**hn={chosen[0]:g}, place={chosen[1]:g}, alias={chosen[2]:g}, alpha={chosen[3]:g}** "
        f"(mean {mean[chosen]:.4f}).",
        "",
        "| hn | place | alias | alpha | " + " | ".join(f"seed {s}" for s in args.seeds) + " | mean | flat |",
        "|---|---|---|---|" + "---|" * len(args.seeds) + "---|---|",
    ]
    for g in sorted(grid, key=lambda g: (-mean[g], grid.index(g))):
        cells = " | ".join(f"{v:.4f}" for v in results[g])
        mark = "chosen" if g == chosen else ("yes" if g in flat else "")
        lines.append(f"| {g[0]:g} | {g[1]:g} | {g[2]:g} | {g[3]:g} | {cells} | {mean[g]:.4f} | {mark} |")
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"chosen {chosen} mean {mean[chosen]:.4f} (best {best:.4f}); wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
