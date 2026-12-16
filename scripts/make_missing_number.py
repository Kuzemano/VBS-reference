"""Evaluation slice "house number absent from the gazetteer" (P5), built from dev and from train.

    python -m scripts.make_missing_number [--gazetteer data/processed/gazetteer.jsonl]
        [--out-dir data/queries] [--seed 20261216] [--n-dev 300] [--n-train 600]

Why: the real test set will contain addresses whose house number is not in the organisers' gazetteer, but the
generator only ever asks for numbers that exist. The leave-one-out probe of the P4 review (pure: 0.990
-> 0.685 on 915 dev address queries) showed that this is the biggest hole of the Pure-IR submission.

For each of two splits (dev -> ``missnum``, train -> ``missnum_train``) the script

1. picks address-type queries (K1-K3) whose target is an ``address`` record with a sane house number (a plain
   number with an optional letter, no ``бб``, no ``/``), whose analysed query text still contains that number,
   and whose street keeps at least two other numbered records after the removal;
2. removes each target and its exact duplicates (any non-street record with the same normalised street and the
   same normalised number within 200 m, e.g. the building way plus the address node, or a shop that carries
   the
   same ``addr:*``) from a copy of the gazetteer;
3. writes a ready input directory ``<out-dir>/<name>/{queries.jsonl,key.jsonl,gazetteer/gazetteer.jsonl}``.

All removals of one split go into one shared gazetteer (a removed target is never in the gazetteer used
for its own query). Removing 300 or 600 targets together is slightly harsher than removing one: a neighbouring
number is
sometimes missing too. The key keeps the true coordinates and adds ``removed`` (how many records were dropped
for this query). Deterministic: fixed seed, id-sorted candidates, gazetteer lines copied verbatim.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

from geoloc.geo import haversine_m, parse_housenumber
from geoloc.io import read_jsonl
from geoloc.normalize import analyze

DEFAULT_SEED = 20261216
DUP_RADIUS_M = 200.0
KINDS = ("K1", "K2", "K3")
MIN_REMAINING_ON_STREET = 2


def _street_key(rec: dict) -> str:
    names = rec.get("names") or {}
    return " ".join(analyze(rec.get("street") or (names.get("name") if rec.get("kind") == "street" else "")))


def _hn_key(rec: dict) -> str:
    return " ".join(analyze(str(rec.get("housenumber") or "")))


def select_and_remove(
    records: list[dict],
    queries: dict[str, str],
    keys: list[dict],
    n: int,
    seed: int,
) -> tuple[list[dict], set[str], dict[str, int]]:
    """Choose up to ``n`` eligible queries: ``(chosen key rows, removed osm_ids, removed per query)``."""
    by_id = {r["osm_id"]: r for r in records}
    by_street_hn: dict[tuple[str, str], list[dict]] = defaultdict(list)
    numbered_on_street: dict[str, int] = defaultdict(int)
    for r in records:
        if r.get("kind") == "street":
            continue
        sk, hk = _street_key(r), _hn_key(r)
        if sk and hk:
            by_street_hn[(sk, hk)].append(r)
        if r.get("kind") == "address" and sk and parse_housenumber(r.get("housenumber")) is not None:
            numbered_on_street[sk] += 1

    eligible: list[dict] = []
    for k in sorted(keys, key=lambda x: str(x["id"])):
        if k.get("ktype") not in KINDS:
            continue
        t = by_id.get(k.get("osm_id"))
        if t is None or t.get("kind") != "address":
            continue
        hn = parse_housenumber(t.get("housenumber"))
        if hn is None or hn.sub or hn.num >= 1000:
            continue
        toks = analyze(queries.get(k["id"], ""))
        if str(hn.num) not in toks and f"{hn.num}{hn.suffix}" not in toks:
            continue
        sk = _street_key(t)
        dups = [
            d
            for d in by_street_hn.get((sk, _hn_key(t)), [])
            if haversine_m(t["lat"], t["lon"], d["lat"], d["lon"]) <= DUP_RADIUS_M
        ]
        n_dup_addr = sum(1 for d in dups if d.get("kind") == "address")
        if numbered_on_street[sk] - n_dup_addr < MIN_REMAINING_ON_STREET:
            continue
        eligible.append({**k, "_dups": [d["osm_id"] for d in dups]})

    rng = random.Random(seed)
    rng.shuffle(eligible)
    chosen = sorted(eligible[:n], key=lambda x: str(x["id"]))
    removed: set[str] = set()
    per_query: dict[str, int] = {}
    for k in chosen:
        removed.update(k["_dups"])
        per_query[k["id"]] = len(k["_dups"])
    out = [
        {kk: vv for kk, vv in k.items() if kk != "_dups"} | {"removed": per_query[k["id"]]} for k in chosen
    ]
    return out, removed, per_query


def build_split(
    name: str, gaz_path: Path, queries_path: Path, key_path: Path, out_dir: Path, n: int, seed: int
) -> dict[str, int]:
    records = read_jsonl(gaz_path)
    queries = {r["id"]: r["text"] for r in read_jsonl(queries_path)}
    keys = read_jsonl(key_path)
    chosen, removed, _ = select_and_remove(records, queries, keys, n, seed)
    assert all(k["osm_id"] in removed for k in chosen)

    d = out_dir / name
    (d / "gazetteer").mkdir(parents=True, exist_ok=True)
    with (
        open(d / "queries.jsonl", "w", encoding="utf-8", newline="\n") as fq,
        open(d / "key.jsonl", "w", encoding="utf-8", newline="\n") as fk,
    ):
        for k in chosen:
            fq.write(json.dumps({"id": k["id"], "text": queries[k["id"]]}, ensure_ascii=False) + "\n")
            fk.write(json.dumps(k, ensure_ascii=False) + "\n")
    kept = 0
    with (
        open(gaz_path, encoding="utf-8") as src,
        open(d / "gazetteer" / "gazetteer.jsonl", "w", encoding="utf-8", newline="\n") as dst,
    ):
        for line in src:
            if not line.strip():
                continue
            if json.loads(line)["osm_id"] in removed:
                continue
            dst.write(line.rstrip("\r\n") + "\n")
            kept += 1
    by_k: dict[str, int] = defaultdict(int)
    for k in chosen:
        by_k[k["ktype"]] += 1
    return {"queries": len(chosen), "removed_records": len(removed), "gazetteer_records": kept, **by_k}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # before argparse: --help prints Cyrillic on a cp1252 console
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gazetteer", default="data/processed/gazetteer.jsonl")
    ap.add_argument("--out-dir", default="data/queries")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--n-dev", type=int, default=300)
    ap.add_argument("--n-train", type=int, default=600)
    args = ap.parse_args(argv)
    out = Path(args.out_dir)
    for name, qn, n, seed in (
        ("missnum", "dev", args.n_dev, args.seed),
        ("missnum_train", "train", args.n_train, args.seed + 1),
    ):
        stats = build_split(
            name,
            Path(args.gazetteer),
            out / f"{qn}.jsonl",
            out / f"{qn}_key.jsonl",
            out,
            n,
            seed,
        )
        print(f"{name}: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
