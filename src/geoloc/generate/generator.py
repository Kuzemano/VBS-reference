"""Orchestration: split targets, fill per-K quotas, ambiguity filter, shuffle, write files.

Deterministic: all randomness comes from ``random.Random`` instances seeded by :func:`derive_seed` from
``(seed, split, K, pass, osm_id)``; iteration orders are sorted. Two runs give byte-identical output.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from geoloc.generate.ambiguity import GeoGrid, canonical_text, norm_hn, norm_street, norm_text
from geoloc.generate.kinds import BUILDERS, KTYPES, Built, Context, Drop
from geoloc.generate.splits import (
    DEV_FRACTION,
    HELDOUT_MUNICIPALITIES,
    SLICE_HELDOUT,
    SLICE_SEEN,
    SLICE_TRAIN,
    assign_slices,
    derive_seed,
    twin_stats,
)

Record = dict[str, Any]
Row = dict[str, Any]

# Target shares for the five "large" K-types; K4 and K7 get what their eligible targets allow (cap 5% each).
PROPORTIONS: dict[str, float] = {"K1": 0.18, "K2": 0.22, "K3": 0.22, "K5": 0.15, "K6": 0.15}
SMALL_CAP = 0.05


@dataclass
class GenConfig:
    seed: int = 20261216
    n_train: int = 15000
    n_dev: int = 1500
    n_heldout: int = 350  # part of n_dev that comes from the held-out municipality
    dev_fraction: float = DEV_FRACTION
    heldout: tuple[str, ...] = HELDOUT_MUNICIPALITIES
    max_variants: int = 3  # train: queries per target (over all K-types)


@dataclass
class GenResult:
    train_rows: list[Row]
    dev_rows: list[Row]
    slices: dict[str, str]  # osm_id -> slice
    pools: dict[str, dict[str, int]]  # slice -> K -> eligible targets (before the ambiguity filter)
    quotas: dict[str, dict[str, int]]  # slice -> K -> planned quota
    drops: dict[str, dict[str, Counter[str]]]  # slice -> K -> reason -> count
    text_collisions: Counter[str] = field(default_factory=Counter)  # slice -> duplicate texts skipped
    twin_groups: tuple[int, int] = (0, 0)  # (groups with more than one record, records in them)
    records_by_id: dict[str, Record] = field(default_factory=dict)


def _casefold_key(text: str) -> str:
    return " ".join(text.casefold().split())


class Generator:
    def __init__(self, records: list[Record], cfg: GenConfig, slices: dict[str, str] | None = None) -> None:
        """``slices`` (osm_id -> slice name) overrides the train/dev split; used by the hidden test set."""
        self.records = records
        self.cfg = cfg
        self.ctx = Context(records)
        if slices is None:
            self.slices = assign_slices(records, cfg.seed, heldout=cfg.heldout, dev_fraction=cfg.dev_fraction)
            slice_names: tuple[str, ...] = (SLICE_TRAIN, SLICE_SEEN, SLICE_HELDOUT)
        else:
            self.slices = slices
            slice_names = tuple(sorted(set(slices.values())))
        self.pools: dict[str, dict[str, list[Record]]] = {s: {k: [] for k in KTYPES} for s in slice_names}
        for rec in sorted(records, key=lambda r: r["osm_id"]):
            for k in self.ctx.eligible_ktypes(rec):
                self.pools[self.slices[rec["osm_id"]]][k].append(rec)
        self.drops: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
        self.quotas: dict[str, dict[str, int]] = defaultdict(dict)
        self.text_collisions: Counter[str] = Counter()
        self._seen_texts: set[str] = set()
        self._seen_canon: dict[str, str] = {}  # canonical text -> target osm_id
        self._variants: Counter[str] = Counter()

    def _collides(self, text: str, key: str, canon: str, osm_id: str) -> bool:
        """True if ``text`` repeats an earlier text or the canonical text of another target's query."""
        return key in self._seen_texts or self._seen_canon.get(canon, osm_id) != osm_id

    # -- one K-type in one slice -------------------------------------------------------------------------
    def _fill(self, slice_name: str, k: str, quota: int, max_variants: int, out: list[Row]) -> None:
        pool = list(self.pools[slice_name][k])
        random.Random(derive_seed(self.cfg.seed, "pool", slice_name, k)).shuffle(pool)
        if k == "K5":
            # genuinely number-less targets (no house number, or native "бб") first, numbered ones top up
            pool.sort(key=lambda r: not self.ctx.is_numberless(r))
        accepted = 0
        builder = BUILDERS[k]
        for variant_pass in range(max_variants):
            if accepted >= quota:
                break
            # targets with the fewest variants so far go first (stable sort keeps the shuffled order)
            order = sorted(
                (r for r in pool if self._variants[r["osm_id"]] <= variant_pass),
                key=lambda r: self._variants[r["osm_id"]],
            )
            for rec in order:
                if accepted >= quota:
                    break
                rng = random.Random(derive_seed(self.cfg.seed, slice_name, k, variant_pass, rec["osm_id"]))
                res = builder(rec, rng, self.ctx)
                if isinstance(res, Drop):
                    self.drops[slice_name][k][res.reason] += 1
                    continue
                assert isinstance(res, Built)
                key = _casefold_key(res.text)
                canon = canonical_text(res.text)
                if self._collides(res.text, key, canon, rec["osm_id"]):
                    self.text_collisions[slice_name] += 1
                    continue
                self._seen_texts.add(key)
                self._seen_canon[canon] = rec["osm_id"]
                self._variants[rec["osm_id"]] += 1
                out.append(
                    {
                        "text": res.text,
                        "lat": rec["lat"],
                        "lon": rec["lon"],
                        "osm_id": rec["osm_id"],
                        "ktype": k,
                        "edits": res.edits,
                        "municipality": rec["municipality"],
                        "settlement": rec["settlement"],
                        "slice": slice_name,
                        "target_had_number": (not self.ctx.is_numberless(rec)) if k == "K5" else None,
                    }
                )
                accepted += 1

    def _generate_slice(self, slice_name: str, n_total: int, max_variants: int) -> list[Row]:
        rows: list[Row] = []

        def run(k: str, quota: int) -> None:
            self.quotas[slice_name][k] = quota
            self._fill(slice_name, k, quota, max_variants, rows)

        cap = int(SMALL_CAP * n_total)
        run("K7", cap)
        run("K4", cap)
        big = ("K5", "K6")  # K5 first: it takes the number-less POIs before K6 can use them
        share = sum(PROPORTIONS[k] for k in PROPORTIONS)
        remaining = n_total - len(rows)
        for k in big:
            run(k, round(remaining * PROPORTIONS[k] / share))
        rest = n_total - len(rows)
        triple = ("K1", "K2", "K3")
        tot = sum(PROPORTIONS[k] for k in triple)
        for i, k in enumerate(triple):
            quota = round(rest * PROPORTIONS[k] / tot) if i < 2 else n_total - len(rows)
            run(k, max(quota, 0))
        return rows

    def run(self) -> GenResult:
        cfg = self.cfg
        dev_rows: list[Row] = []
        dev_rows += self._generate_slice(SLICE_HELDOUT, cfg.n_heldout, 1)
        dev_rows += self._generate_slice(SLICE_SEEN, cfg.n_dev - cfg.n_heldout, 1)
        # Train is generated after dev so that no train text can equal a dev text (texts are de-duplicated
        # across the whole run), and train targets come only from the "train" slice.
        # dev/held-out objects are not named in train queries either (as K5 landmarks)
        self.ctx.blocked_landmarks = {i for i, s in self.slices.items() if s != SLICE_TRAIN}
        train_rows = self._generate_slice(SLICE_TRAIN, cfg.n_train, cfg.max_variants)
        random.Random(derive_seed(cfg.seed, "shuffle", "dev")).shuffle(dev_rows)
        random.Random(derive_seed(cfg.seed, "shuffle", "train")).shuffle(train_rows)
        pools = {s: {k: len(v) for k, v in by_k.items()} for s, by_k in self.pools.items()}
        return GenResult(
            train_rows=train_rows,
            dev_rows=dev_rows,
            slices=self.slices,
            pools=pools,
            quotas={s: dict(q) for s, q in self.quotas.items()},
            drops={s: {k: Counter(c) for k, c in d.items()} for s, d in self.drops.items()},
            text_collisions=self.text_collisions,
            twin_groups=twin_stats(self.records),
            records_by_id={r["osm_id"]: r for r in self.records},
        )


# -- output -------------------------------------------------------------------------------------------------


def split_outputs(rows: Iterable[Row], prefix: str) -> tuple[list[Row], list[Row]]:
    """Assign ids ``<prefix>000001``... in the (already shuffled) order; return (queries, keys)."""
    queries: list[Row] = []
    keys: list[Row] = []
    for i, row in enumerate(rows, start=1):
        qid = f"{prefix}{i:06d}"
        queries.append({"id": qid, "text": row["text"]})
        keys.append(
            {
                "id": qid,
                "lat": row["lat"],
                "lon": row["lon"],
                "osm_id": row["osm_id"],
                "ktype": row["ktype"],
                "edits": row["edits"],
                "municipality": row["municipality"],
                "settlement": row["settlement"],
                "slice": row["slice"],
                "target_had_number": row["target_had_number"],
            }
        )
    return queries, keys


def twin_leaks(
    train_key: list[Row], dev_key: list[Row], records_by_id: dict[str, Record], radius_m: float = 50.0
) -> tuple[int, int]:
    """Dev targets with a train target within ``radius_m`` that has the same normalized street+number
    (first count) or the same normalized POI name (second count)."""
    train_recs = [records_by_id[i] for i in sorted({k["osm_id"] for k in train_key})]
    grid = GeoGrid(train_recs)

    def addr(r: Record) -> tuple[str, str] | None:
        if r.get("street") and r.get("housenumber"):
            return norm_street(r["street"]), norm_hn(r["housenumber"])
        return None

    def name(r: Record) -> str | None:
        return norm_text(r["names"].get("name")) if r["kind"] == "poi" and r["names"].get("name") else None

    n_addr = n_name = 0
    for osm_id in sorted({k["osm_id"] for k in dev_key}):
        t = records_by_id[osm_id]
        ak, nk = addr(t), name(t)
        near = [r for r, _d in grid.within(t["lat"], t["lon"], radius_m)]
        n_addr += bool(ak and any(addr(r) == ak for r in near))
        n_name += bool(nk and any(name(r) == nk for r in near))
    return n_addr, n_name


def check_leakage(
    train_q: list[Row],
    train_key: list[Row],
    dev_q: list[Row],
    dev_key: list[Row],
    records_by_id: dict[str, Record],
    heldout: Iterable[str] = HELDOUT_MUNICIPALITIES,
) -> list[tuple[str, bool, str]]:
    """Leakage checks on written outputs: ``(name, passed, detail)`` per check."""
    held = set(heldout)
    results: list[tuple[str, bool, str]] = []

    train_ids = {k["osm_id"] for k in train_key}
    dev_ids = {k["osm_id"] for k in dev_key}
    overlap = sorted(train_ids & dev_ids)
    results.append(("no target osm_id shared by train and dev", not overlap, f"{len(overlap)} shared"))

    held_in_train = [k["id"] for k in train_key if k["municipality"] in held]
    results.append(
        ("no held-out-municipality target in train", not held_in_train, f"{len(held_in_train)} found")
    )
    held_slice_wrong = [
        k["id"] for k in dev_key if (k["slice"] == SLICE_HELDOUT) != (k["municipality"] in held)
    ]
    results.append(
        (
            "held-out slice == held-out municipality in dev",
            not held_slice_wrong,
            f"{len(held_slice_wrong)} mismatches",
        )
    )

    train_texts = {_casefold_key(q["text"]) for q in train_q}
    dup = [q["id"] for q in dev_q if _casefold_key(q["text"]) in train_texts]
    results.append(("no dev query text equal to a train query text", not dup, f"{len(dup)} equal"))

    for label, qs, ks in (("train", train_q, train_key), ("dev", dev_q, dev_key)):
        same = [q["id"] for q in qs] == [k["id"] for k in ks] and len({q["id"] for q in qs}) == len(qs)
        results.append(
            (f"{label}: query ids and key ids match 1:1 (same order, unique)", same, f"{len(qs)} / {len(ks)}")
        )
        bad = 0
        for k in ks:
            rec = records_by_id.get(k["osm_id"])
            if rec is None or rec["lat"] != k["lat"] or rec["lon"] != k["lon"]:
                bad += 1
        results.append(
            (f"{label}: every key lat/lon equals its target record", bad == 0, f"{bad} mismatches")
        )

    n_addr, n_name = twin_leaks(train_key, dev_key, records_by_id)
    results.append(
        (
            "no dev target has a train target within 50 m with the same street+number / the same name",
            n_addr == 0 and n_name == 0,
            f"{n_addr} same street+number, {n_name} same name",
        )
    )

    seen_in_train = [k["id"] for k in train_key if k["slice"] != SLICE_TRAIN]
    results.append(("train keys all carry slice 'train'", not seen_in_train, f"{len(seen_in_train)} others"))
    return results


@dataclass
class Outputs:
    train_queries: list[Row]
    train_keys: list[Row]
    dev_queries: list[Row]
    dev_keys: list[Row]
    result: GenResult
    leakage: list[tuple[str, bool, str]]


def generate_all(records: list[Record], cfg: GenConfig) -> Outputs:
    """Run the whole pipeline in memory (what ``scripts.generate_queries`` writes to disk)."""
    result = Generator(records, cfg).run()
    train_q, train_k = split_outputs(result.train_rows, "tr")
    dev_q, dev_k = split_outputs(result.dev_rows, "dv")
    leakage = check_leakage(train_q, train_k, dev_q, dev_k, result.records_by_id, cfg.heldout)
    return Outputs(train_q, train_k, dev_q, dev_k, result, leakage)
