"""Build the HIDDEN test set (Predlog.md 3.3) under ``secret/test/`` (git-ignored, never published).

Usage: python -m scripts.make_test_set [--gazetteer data/processed/gazetteer.jsonl]
           [--queries-dir data/queries] [--real-dir data/real] [--out-dir secret/test]
           [--seed-file secret/test_seed.txt]
           [--n-generated 1850] [--n-heldout 375] [--max-variants 3] [--force]

The secret seed is created once (``secrets.randbits(64)``) in the seed file and reused afterwards; it is never
printed or written anywhere else. Re-running with the same seed file, gazetteer, train/dev files and
real files gives byte-identical output. Existing outputs are never overwritten without ``--force``.

Outputs in ``--out-dir``: ``queries.jsonl`` (id, text), ``key.jsonl``, ``TEST_README.md`` and
``input/{queries.jsonl,gazetteer/gazetteer.jsonl}`` (the directory to mount as ``/input``).
"""

from __future__ import annotations

import argparse
import hashlib
import secrets
import shutil
import sys
import time
from pathlib import Path

from geoloc.generate.testset import TestConfig, build_test_set, real_overlap_with_train_dev, render_readme
from geoloc.io import read_jsonl, write_jsonl

DEFAULT_OUT_DIR = Path("secret/test")
DEFAULT_SEED_FILE = Path("secret/test_seed.txt")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_or_create_seed(path: Path) -> int:
    """Read the secret seed; create it (once, atomically) if the file does not exist."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(f"{secrets.randbits(64)}\n")
        except FileExistsError:
            pass
    return int(path.read_text(encoding="utf-8").strip())


def main(argv: list[str] | None = None) -> int:
    d = TestConfig(seed=0)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gazetteer", type=Path, default=Path("data/processed/gazetteer.jsonl"))
    ap.add_argument("--queries-dir", type=Path, default=Path("data/queries"))
    ap.add_argument("--real-dir", type=Path, default=Path("data/real"))
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--seed-file", type=Path, default=DEFAULT_SEED_FILE)
    ap.add_argument("--n-generated", type=int, default=d.n_generated)
    ap.add_argument("--n-heldout", type=int, default=d.n_heldout)
    ap.add_argument(
        "--max-variants", type=int, default=d.max_variants, help="queries per target (all K-types)"
    )
    ap.add_argument("--force", action="store_true", help="overwrite existing outputs")
    args = ap.parse_args(argv)

    out = args.out_dir
    outputs = [
        out / "queries.jsonl",
        out / "key.jsonl",
        out / "TEST_README.md",
        out / "input" / "queries.jsonl",
        out / "input" / "gazetteer" / "gazetteer.jsonl",
    ]
    inputs = [
        args.gazetteer,
        *(args.queries_dir / n for n in ("train.jsonl", "train_key.jsonl", "dev.jsonl", "dev_key.jsonl")),
        args.real_dir / "real.jsonl",
        args.real_dir / "real_key.jsonl",
    ]
    for p in inputs:
        if not p.is_file():
            print(f"error: input not found: {p}", file=sys.stderr)
            return 2
    resolved_in = {p.resolve() for p in inputs}
    for p in outputs:
        if p.suffix == ".pbf" or p.resolve() in resolved_in:
            print(f"error: refusing to write to {p}", file=sys.stderr)
            return 2
        if p.exists() and not args.force:
            print(f"error: {p} exists; pass --force to overwrite", file=sys.stderr)
            return 2

    seed = load_or_create_seed(args.seed_file)
    cfg = TestConfig(
        seed=seed, n_generated=args.n_generated, n_heldout=args.n_heldout, max_variants=args.max_variants
    )
    t0 = time.perf_counter()
    records = read_jsonl(args.gazetteer, strict=True)
    qd, rd = args.queries_dir, args.real_dir
    train_q, train_k = (
        read_jsonl(qd / "train.jsonl", strict=True),
        read_jsonl(qd / "train_key.jsonl", strict=True),
    )
    dev_q, dev_k = read_jsonl(qd / "dev.jsonl", strict=True), read_jsonl(qd / "dev_key.jsonl", strict=True)
    real, real_k = read_jsonl(rd / "real.jsonl", strict=True), read_jsonl(rd / "real_key.jsonl", strict=True)
    ts = build_test_set(records, train_q, train_k, dev_q, dev_k, real, real_k, cfg)

    failed = [name for name, ok, _ in ts.leakage if not ok]
    if failed:
        print("error: leakage checks failed, nothing written: " + "; ".join(failed), file=sys.stderr)
        return 1

    write_jsonl(out / "queries.jsonl", ts.queries)
    write_jsonl(out / "key.jsonl", ts.keys)
    write_jsonl(out / "input" / "queries.jsonl", ts.queries)
    gaz_copy = out / "input" / "gazetteer" / "gazetteer.jsonl"
    gaz_copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.gazetteer, gaz_copy)

    hashes = {
        "queries.jsonl": sha256_file(out / "queries.jsonl"),
        "key.jsonl": sha256_file(out / "key.jsonl"),
        "input/queries.jsonl": sha256_file(out / "input" / "queries.jsonl"),
        "input/gazetteer/gazetteer.jsonl": sha256_file(gaz_copy),
    }
    for p in inputs[1:]:
        hashes[f"(source) {p.parent.name}/{p.name}"] = sha256_file(p)
    near = real_overlap_with_train_dev(ts.keys, train_k, dev_k)
    text = render_readme(ts, cfg, hashes, len(records), near)
    with open(out / "TEST_README.md", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)

    n_by_part: dict[str, int] = {}
    for k in ts.keys:
        n_by_part[k["part"]] = n_by_part.get(k["part"], 0) + 1
    print(f"test set: {len(ts.queries)} queries {dict(sorted(n_by_part.items()))} -> {out}")
    for name, ok, detail in ts.leakage:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    print(f"generation time {time.perf_counter() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
