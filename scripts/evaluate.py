"""Score a predictions file against an answer key with the official metric.

Usage:
    python -m scripts.evaluate --pred <predictions.jsonl> --key <key.jsonl> [--group slice]
        [--recall-from <candidates.jsonl>]            candidate recall@1/10/50 ({"id", "candidates": [...]})
        [--runtime-s <s> [--n-queries <n>]]           report ms/query
        [--dump-per-query <path>]                     jsonl: id, ktype, slice, d (null = inf), s, status
        [--append-experiments experiments/EXPERIMENTS.md --name <str> --commit <sha> --config <str>]
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import math
import shlex
import sys
from pathlib import Path

from geoloc.evaluate import (
    compute_recall,
    evaluate,
    format_experiment_entry,
    format_markdown,
    format_recall_markdown,
)
from geoloc.io import read_jsonl, write_jsonl


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pred", required=True, help="predictions.jsonl")
    ap.add_argument("--key", required=True, help="answer key jsonl (id, lat, lon, ktype, ...)")
    ap.add_argument("--group", action="append", default=[], help="extra key field to break down by")
    ap.add_argument("--title", default="Evaluation")
    ap.add_argument("--recall-from", help="candidates.jsonl from `geoloc.predict --candidates-out`")
    ap.add_argument("--runtime-s", type=float, help="wall-clock seconds of the predict run")
    ap.add_argument("--n-queries", type=int, help="number of queries (default: key size)")
    ap.add_argument("--dump-per-query", help="write per-query results (jsonl) to this path")
    ap.add_argument("--append-experiments", help="append a markdown entry to this EXPERIMENTS.md")
    ap.add_argument("--name", help="experiment name (with --append-experiments)")
    ap.add_argument("--commit", help="commit sha (with --append-experiments)")
    ap.add_argument("--config", help="config description (with --append-experiments)")
    ap.add_argument("--mode", default="baseline", help="mode label for the entry (default: baseline)")
    ap.add_argument("--notes", default="", help="notes / decision text for the entry")
    ap.add_argument("--date", default=None, help="entry date (default: today, ISO)")
    args = ap.parse_args(argv)
    if args.append_experiments and not (args.name and args.commit and args.config):
        ap.error("--append-experiments requires --name, --commit and --config")

    user_groups = tuple(dict.fromkeys(args.group))
    all_groups = tuple(dict.fromkeys([*user_groups, "slice"]))  # "slice" feeds the entry and the dump
    key_rows = read_jsonl(args.key, strict=True)
    result = evaluate(read_jsonl(args.pred), key_rows, group_fields=all_groups)

    recall = None
    if args.recall_from:
        recall = compute_recall(read_jsonl(args.recall_from), key_rows, group_fields=all_groups)

    n_queries = args.n_queries if args.n_queries is not None else len(key_rows)
    out = [format_markdown(result, title=args.title, groups=user_groups)]
    if recall is not None:
        out += ["", format_recall_markdown(recall, groups=user_groups)]
    if args.runtime_s is not None:
        ms = 1000.0 * args.runtime_s / max(1, n_queries)
        out += ["", f"runtime: {args.runtime_s:.2f} s, {ms:.3f} ms/query (n={n_queries})"]
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(out))

    if args.dump_per_query:
        rows = []
        for pq, kr in zip(result.per_query, key_rows, strict=True):
            d = pq["d"]
            rows.append(
                {
                    "id": pq["id"],
                    "ktype": pq["ktype"],
                    "slice": kr.get("slice"),
                    "d": None if (d is None or math.isinf(d)) else d,
                    "s": pq["s"],
                    "status": pq["status"],
                }
            )
        write_jsonl(args.dump_per_query, rows)

    if args.append_experiments:
        entry = format_experiment_entry(
            result,
            name=args.name,
            commit=args.commit,
            config=args.config,
            date=args.date or datetime.date.today().isoformat(),
            key_sha256=sha256_file(args.key),
            pred_sha256=sha256_file(args.pred),
            mode=args.mode,
            command="python -m scripts.evaluate " + shlex.join(argv if argv is not None else sys.argv[1:]),
            recall=recall,
            runtime_s=args.runtime_s,
            n_queries=n_queries if args.runtime_s is not None else None,
            notes=args.notes,
        )
        with open(args.append_experiments, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(entry)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
