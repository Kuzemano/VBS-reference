"""Two regression probes for the hybrid resolver (P5 reviewer findings), built from the gazetteer itself.

    python -m scripts.p5_probes [--gazetteer data/processed/gazetteer.jsonl] [--n-streets 120]
        [--seed 20261216]

``preposition``  every POI whose name contains a landmark preposition ("Кај Џино", "Жичница до
                 Милениумски крст - Водно"), queried by its name alone and by "name, municipality". The
                 answer is that POI (or a same-named one); the Pure-IR ranking finds all of them, so hybrid
                 must be at least as good (a landmark route that swallows such a name is a regression).
``unnumbered``   street entities that have no numbered record at all (so no number and no neighbour exists),
                 queried as "ул. <name> бр. 7". There is no true point; the score uses the distance to the
                 nearest record of that street, i.e. "the prediction is on the street". Pure and hybrid are
                 reported side by side.

Deterministic: fixed seed, sorted iteration.
"""

from __future__ import annotations

import argparse
import random
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np

from geoloc.geo import haversine_m, parse_housenumber, score_from_distance
from geoloc.normalize import analyze, ascii_fold
from geoloc.parse import LANDMARK_PREPS

DEFAULT_SEED = 20261216
_PREPS = frozenset(p[0] for p in LANDMARK_PREPS if len(p) == 1)


def preposition_pois(records: list[dict[str, Any]]) -> list[int]:
    """Rows of the POIs whose name contains a landmark preposition as a whole word."""
    out = []
    for i, r in enumerate(records):
        nm = (r.get("names") or {}).get("name") if isinstance(r.get("names"), dict) else None
        if r.get("kind") == "poi" and isinstance(nm, str):
            toks = [ascii_fold(t) for t in re.findall(r"[^\W\d_]+", nm)]
            if any(t in _PREPS for t in toks):
                out.append(i)
    return out


def preposition_queries(records: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """``(text, target row)``: the name alone and the name with the municipality, for every such POI."""
    qs: list[tuple[str, int]] = []
    for i in preposition_pois(records):
        name = records[i]["names"]["name"]
        qs.append((name, i))
        muni = records[i].get("municipality")
        if isinstance(muni, str) and muni:
            qs.append((f"{name}, {muni}", i))
    return qs


def preposition_variant_queries(
    records: list[dict[str, Any]], seed: int = DEFAULT_SEED
) -> list[tuple[str, str, int]]:
    """``(group, text, target row)``: the same POIs as real people write them (reviewer probe).

    Groups: ``lower``, ``latin_plain``, ``latin_official``, ``cat_prefix`` ("ресторан Кај Злате"),
    ``cat_suffix``, ``with_city``, ``latin_muni``, ``typo`` (one character edit of one word) and
    ``with_street`` ("name, street" without a number).
    """
    from geoloc.generate.noise import apply_typos
    from geoloc.normalize import to_latin_official, to_latin_plain

    rng = random.Random(seed)
    out: list[tuple[str, str, int]] = []
    for i in preposition_pois(records):
        nm = records[i]["names"]["name"]
        muni = records[i].get("municipality") or ""
        variants = {
            "lower": nm.lower(),
            "latin_plain": to_latin_plain(nm) or nm,
            "latin_official": to_latin_official(nm) or nm,
            "cat_prefix": "ресторан " + nm,
            "cat_suffix": nm + " ресторан",
            "with_city": nm + ", Скопје",
            "latin_muni": to_latin_plain(f"{nm} {muni}") or nm,
        }
        words, _ = apply_typos(nm.split(), rng, 1)
        variants["typo"] = " ".join(words)
        if records[i].get("street"):
            variants["with_street"] = f"{nm}, {records[i]['street']}"
        out.extend((g, t, i) for g, t in variants.items())
    return out


def unnumbered_street_queries(kg, n: int, seed: int = DEFAULT_SEED) -> list[tuple[str, list[int]]]:
    """``(query, member rows)`` for ``n`` street entities with no numbered record (name unique to them)."""
    records = kg.records
    numbered = {
        i
        for i, r in enumerate(records)
        if r.get("kind") in ("address", "poi") and parse_housenumber(r.get("housenumber")) is not None
    }
    has_numbers = [any(m in numbered for m in st.members) for st in kg.streets]
    cand: list[int] = []
    for j, st in enumerate(kg.streets):
        if has_numbers[j] or not st.members:
            continue
        if any(has_numbers[k] for k in kg.streets_by_name.get(frozenset(st.key.split()), [])):
            continue  # a same-named street elsewhere has numbers: the query would be legitimately ambiguous
        if not re.search(r"[^\W\d_]", st.key) or any(t.startswith("ulica_") for t in st.key.split()):
            continue
        cand.append(j)
    random.Random(seed).shuffle(cand)
    out: list[tuple[str, list[int]]] = []
    for j in sorted(cand[:n]):
        st = kg.streets[j]
        label = ""
        for m in st.members:
            r = records[m]
            label = (r.get("street") or (r.get("names") or {}).get("name") or "").strip()
            if label:
                break
        if label:
            out.append((f"ул. {label} бр. 7", list(st.members)))
    return out


def _score_variants(records, resolver, retriever, seed, best) -> dict[str, Any]:
    vq = preposition_variant_queries(records, seed)
    texts = [t for _, t, _ in vq]
    pure = retriever.search_batch(texts, 1)
    hyb = resolver.resolve_all(texts)
    groups: dict[str, dict[str, Any]] = {}
    for (g, t, row), p, h in zip(vq, pure, hyb, strict=True):
        sp = best(row, records[p[0].index]["lat"], records[p[0].index]["lon"]) if p else 0.0
        sh = 0.0 if isinstance(h, Exception) else best(row, h.lat, h.lon)
        d = groups.setdefault(g, {"n": 0, "pure": 0.0, "hybrid": 0.0, "worse": []})
        d["n"] += 1
        d["pure"] += sp
        d["hybrid"] += sh
        if sh < sp - 1e-9:
            d["worse"].append(t)
    for d in groups.values():
        d["pure"] /= d["n"]
        d["hybrid"] /= d["n"]
    return groups


def evaluate_probes(
    records: list[dict[str, Any]], resolver, retriever, n_streets: int, seed: int
) -> dict[str, Any]:
    """Pure and hybrid scores on both probes (``resolver`` is a built :class:`HybridResolver`)."""
    out: dict[str, Any] = {}
    pq = preposition_queries(records)
    texts = [t for t, _ in pq]
    pure = retriever.search_batch(texts, 1)
    hyb = resolver.resolve_all(texts)
    sp, sh = [], []
    same_name: dict[tuple[str, ...], list[int]] = {}
    for _, row in pq:
        same_name.setdefault(tuple(analyze(records[row]["names"]["name"])), []).append(row)

    def best(row: int, lat: float, lon: float) -> float:
        """Same-named POIs are interchangeable (two "Кај Злате" exist): the closest one counts."""
        peers = {row, *same_name[tuple(analyze(records[row]["names"]["name"]))]}
        d = min(haversine_m(records[k]["lat"], records[k]["lon"], lat, lon) for k in peers)
        return score_from_distance(d)

    for (_, row), p, h in zip(pq, pure, hyb, strict=True):
        sp.append(best(row, records[p[0].index]["lat"], records[p[0].index]["lon"]) if p else 0.0)
        sh.append(0.0 if isinstance(h, Exception) else best(row, h.lat, h.lon))
    out["preposition"] = {
        "n": len(pq),
        "pure": float(np.mean(sp)),
        "hybrid": float(np.mean(sh)),
        "worse": [t for (t, _), a, b in zip(pq, sp, sh, strict=True) if b < a - 1e-9],
    }
    out["variants"] = _score_variants(records, resolver, retriever, seed, best)
    us = unnumbered_street_queries(resolver.kg, n_streets, seed)
    texts = [t for t, _ in us]
    pure = retriever.search_batch(texts, 1)
    hyb = resolver.resolve_all(texts)

    def on_street(members: list[int], lat: float, lon: float) -> float:
        d = min(haversine_m(lat, lon, records[m]["lat"], records[m]["lon"]) for m in members)
        return score_from_distance(d)

    sp, sh = [], []
    for (_, members), p, h in zip(us, pure, hyb, strict=True):
        sp.append(on_street(members, records[p[0].index]["lat"], records[p[0].index]["lon"]) if p else 0.0)
        sh.append(0.0 if isinstance(h, Exception) else on_street(members, h.lat, h.lon))
    out["unnumbered"] = {"n": len(us), "pure": float(np.mean(sp)), "hybrid": float(np.mean(sh))}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gazetteer", default="data/processed/gazetteer.jsonl")
    ap.add_argument("--n-streets", type=int, default=120)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = ap.parse_args(argv)
    from geoloc.hybrid import HybridResolver
    from geoloc.predict import load_gazetteer

    records = load_gazetteer(Path(args.gazetteer))
    hr = HybridResolver.build(records)
    res = evaluate_probes(records, hr, hr.pr, args.n_streets, args.seed)
    sys.stdout.reconfigure(encoding="utf-8")
    for name, r in res.items():
        if name == "variants":
            for g, d in r.items():
                line = f"variant {g}: n={d['n']} pure={d['pure']:.4f} hybrid={d['hybrid']:.4f}"
                print(f"{line} worse={len(d['worse'])}")
                for t in d["worse"]:
                    print(f"   hybrid worse than pure: {t!r}")
            continue
        print(f"{name}: n={r['n']} pure={r['pure']:.4f} hybrid={r['hybrid']:.4f}")
        for t in r.get("worse", []):
            print(f"   hybrid worse than pure: {t!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
