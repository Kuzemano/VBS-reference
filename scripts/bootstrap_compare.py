"""Paired bootstrap comparison of two per-query result dumps (from ``scripts.evaluate --dump-per-query``).

    python -m scripts.bootstrap_compare --a baseline_pq.jsonl --b pure_pq.jsonl [--resamples 1000] [--seed
    20261216]
        [--label-a baseline --label-b pure] [--out table.md]

The same resampled query indices are applied to both runs, so the interval is for the *paired* difference
``mean(s_b) - mean(s_a)`` (not for each run separately). Reported: mean difference with a 95% percentile
interval,
overall, per K type and per slice (each group is resampled within itself). ``excludes 0`` is true when the
interval
does not contain 0. Rows are matched by id; ids present in only one file are an error.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

from geoloc.io import read_jsonl

DEFAULT_SEED = 20261216


def paired_bootstrap(
    diffs: np.ndarray, resamples: int = 1000, seed: int = DEFAULT_SEED, level: float = 0.95
) -> tuple[float, float, float]:
    """Mean of ``diffs`` with its percentile interval over ``resamples`` bootstrap resamples (fixed seed)."""
    n = len(diffs)
    if n == 0:
        return 0.0, 0.0, 0.0
    rng = np.random.RandomState(seed)
    means = np.empty(resamples)
    for r in range(resamples):
        means[r] = diffs[rng.randint(0, n, size=n)].mean()
    lo, hi = np.percentile(means, [50 * (1 - level), 50 * (1 + level)])
    return float(diffs.mean()), float(lo), float(hi)


def load_scores(path: str | Path) -> dict[str, tuple[float, str | None, str | None]]:
    out: dict[str, tuple[float, str | None, str | None]] = {}
    for r in read_jsonl(path):
        out[str(r["id"])] = (float(r["s"]), r.get("ktype"), r.get("slice"))
    return out


def compare(
    a: dict[str, tuple[float, str | None, str | None]],
    b: dict[str, tuple[float, str | None, str | None]],
    resamples: int = 1000,
    seed: int = DEFAULT_SEED,
) -> list[tuple[str, int, float, float, float, float, float]]:
    """Rows ``(group, n, mean_a, mean_b, diff, lo, hi)`` for overall, each K type and each slice."""
    if set(a) != set(b):
        raise ValueError(f"the two dumps do not cover the same ids ({len(set(a) ^ set(b))} differ)")
    ids = sorted(a)
    groups: dict[str, list[str]] = defaultdict(list)
    groups["overall"] = ids
    for i in ids:
        if a[i][1] is not None:
            groups[str(a[i][1])].append(i)
        if a[i][2] is not None:
            groups[f"slice={a[i][2]}"].append(i)
    rows = []
    for g in ["overall", *sorted(k for k in groups if k != "overall")]:
        sa = np.array([a[i][0] for i in groups[g]])
        sb = np.array([b[i][0] for i in groups[g]])
        diff, lo, hi = paired_bootstrap(sb - sa, resamples, seed)
        rows.append((g, len(sa), float(sa.mean()), float(sb.mean()), diff, lo, hi))
    return rows


def format_table(rows: list[tuple[str, int, float, float, float, float, float]], la: str, lb: str) -> str:
    lines = [
        f"| group | n | {la} | {lb} | diff ({lb} - {la}) | 95% CI | excludes 0 |",
        "|---|---|---|---|---|---|---|",
    ]
    for g, n, ma, mb, d, lo, hi in rows:
        sig = "yes" if (lo > 0 or hi < 0) else "no"
        lines.append(f"| {g} | {n} | {ma:.4f} | {mb:.4f} | {d:+.4f} | [{lo:+.4f}, {hi:+.4f}] | {sig} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", required=True, help="per-query dump of the reference run (e.g. baseline)")
    ap.add_argument("--b", required=True, help="per-query dump of the run under test")
    ap.add_argument("--label-a", default="A")
    ap.add_argument("--label-b", default="B")
    ap.add_argument("--resamples", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--out", help="also write the table to this file")
    args = ap.parse_args(argv)
    rows = compare(load_scores(args.a), load_scores(args.b), args.resamples, args.seed)
    table = format_table(rows, args.label_a, args.label_b)
    sys.stdout.reconfigure(encoding="utf-8")
    print(table)
    if args.out:
        Path(args.out).write_text(table + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
