"""Score a predictions file against an answer key with the official metric.

Usage: python -m scripts.evaluate --pred <predictions.jsonl> --key <key.jsonl> [--group municipality]
"""

from __future__ import annotations

import argparse
import sys

from geoloc.evaluate import evaluate, format_markdown
from geoloc.io import read_jsonl


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pred", required=True, help="predictions.jsonl")
    ap.add_argument("--key", required=True, help="answer key jsonl (id, lat, lon, ktype, ...)")
    ap.add_argument("--group", action="append", default=[], help="extra key field to break down by")
    ap.add_argument("--title", default="Evaluation")
    args = ap.parse_args(argv)

    result = evaluate(
        read_jsonl(args.pred), read_jsonl(args.key, strict=True), group_fields=tuple(args.group)
    )
    sys.stdout.reconfigure(encoding="utf-8")
    print(format_markdown(result, title=args.title))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
