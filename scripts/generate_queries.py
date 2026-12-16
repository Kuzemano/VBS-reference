"""Generate synthetic train/dev queries (K1-K7) from the gazetteer with leakage-safe splits.

Usage: python -m scripts.generate_queries [--gazetteer data/processed/gazetteer.jsonl]
           [--out-dir data/queries] [--report reports/queries_stats.md] [--seed 20261216] [--force]

Outputs ``{train,dev}.jsonl`` (id, text) and ``{train,dev}_key.jsonl`` (answers and metadata). Existing
files are never overwritten without ``--force``. Deterministic: the same inputs give byte-identical files.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from geoloc.generate.generator import GenConfig, generate_all
from geoloc.generate.report import render_queries_report
from geoloc.io import read_jsonl, write_jsonl

DEFAULT_GAZETTEER = Path("data/processed/gazetteer.jsonl")
DEFAULT_OUT_DIR = Path("data/queries")
DEFAULT_REPORT = Path("reports/queries_stats.md")


def main(argv: list[str] | None = None) -> int:
    defaults = GenConfig()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gazetteer", type=Path, default=DEFAULT_GAZETTEER)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    ap.add_argument("--seed", type=int, default=defaults.seed)
    ap.add_argument("--n-train", type=int, default=defaults.n_train)
    ap.add_argument("--n-dev", type=int, default=defaults.n_dev)
    ap.add_argument("--n-heldout", type=int, default=defaults.n_heldout)
    ap.add_argument("--force", action="store_true", help="overwrite existing outputs")
    args = ap.parse_args(argv)

    if not args.gazetteer.is_file():
        print(f"error: gazetteer not found: {args.gazetteer}", file=sys.stderr)
        return 2
    names = ["train.jsonl", "train_key.jsonl", "dev.jsonl", "dev_key.jsonl"]
    targets = [args.out_dir / n for n in names] + [args.report]
    for t in targets:
        if t.suffix == ".pbf" or t.resolve() == args.gazetteer.resolve():
            print(f"error: refusing to write to {t}", file=sys.stderr)
            return 2
        if t.exists() and not args.force:
            print(f"error: {t} exists; pass --force to overwrite", file=sys.stderr)
            return 2

    cfg = GenConfig(seed=args.seed, n_train=args.n_train, n_dev=args.n_dev, n_heldout=args.n_heldout)
    t0 = time.perf_counter()
    records = read_jsonl(args.gazetteer, strict=True)
    out = generate_all(records, cfg)
    elapsed = time.perf_counter() - t0

    failed = [name for name, ok, _ in out.leakage if not ok]
    if failed:
        print("error: leakage checks failed, nothing written: " + "; ".join(failed), file=sys.stderr)
        return 1
    write_jsonl(args.out_dir / "train.jsonl", out.train_queries)
    write_jsonl(args.out_dir / "train_key.jsonl", out.train_keys)
    write_jsonl(args.out_dir / "dev.jsonl", out.dev_queries)
    write_jsonl(args.out_dir / "dev_key.jsonl", out.dev_keys)
    text = render_queries_report(
        out.result, cfg, out.leakage, len(records), dev_queries=out.dev_queries, dev_keys=out.dev_keys
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with open(args.report, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"train: {len(out.train_queries)} queries, dev: {len(out.dev_queries)} queries -> {args.out_dir}")
    for name, ok, detail in out.leakage:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    print(f"wrote report {args.report}")
    print(f"generation time {elapsed:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
