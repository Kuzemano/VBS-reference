"""Hidden test set (Predlog.md 3.3): (a) new targets, (b) held-out municipality targets, (c) real subset.

The generator rules are the public ones (``kinds.py``); only the target choice and the random draws depend on
a SECRET seed that the caller supplies. Test targets are records that are not the target of any train or dev
query and whose twin group (``splits.build_groups``) contains no train or dev target. Held-out targets are the
held-out municipality's remaining records. At most ``max_variants`` queries per target (default 3).

Pure functions: the same ``(records, train/dev files, real rows, seed, config)`` give byte-identical output.
"""

from __future__ import annotations

import copy
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from geoloc.generate.ambiguity import canonical_text
from geoloc.generate.generator import GenConfig, Generator, Row, _casefold_key
from geoloc.generate.splits import HELDOUT_MUNICIPALITIES, build_groups, derive_seed
from geoloc.geo import haversine_m
from geoloc.normalize import analyze

Record = dict[str, Any]

PART_NEW = "new"
PART_HELDOUT = "heldout"
PART_REAL = "real"
PART_EXCLUDED = "excluded"  # records that may not be test targets (train/dev targets and their twins)


@dataclass
class TestConfig:
    """Sizes of the generated part. ``n_generated`` is independent of the number of real rows."""

    __test__ = False  # not a pytest class

    seed: int
    n_generated: int = 1850  # 2000 minus the ~150 real rows
    n_heldout: int = 375  # part (b), like dev (350) but a little more
    heldout: tuple[str, ...] = HELDOUT_MUNICIPALITIES
    max_variants: int = (
        3  # queries per target over all K-types (train uses 3, dev 1; the pools here are small)
    )


FITTED_KS: tuple[str, ...] = ("K1", "K2", "K3", "K5", "K6")  # K4/K7 are small by design (cap, pool-limited)


@dataclass
class TestSet:
    __test__ = False

    queries: list[Row]
    keys: list[Row]
    leakage: list[tuple[str, bool, str]]
    pools: dict[str, dict[str, int]]  # part -> K -> eligible targets
    pool_targets: dict[str, int]  # part -> distinct targets that are eligible for at least one K-type
    quotas: dict[str, dict[str, int]]
    drops: dict[str, dict[str, Counter[str]]]
    text_collisions: Counter[str] = field(default_factory=Counter)
    n_real_text_collisions: int = 0
    n_real_generated_dups: int = 0


def analyzed(text: str) -> tuple[str, ...]:
    """Query text as the retrieval tokenizer sees it (the equality notion used for the leakage rule)."""
    return tuple(analyze(text))


class TestGenerator(Generator):
    __test__ = False

    def __init__(
        self,
        records: list[Record],
        cfg: GenConfig,
        slices: dict[str, str],
        blocked_queries: Iterable[tuple[str, str]],
    ) -> None:
        """``blocked_queries``: ``(text, target osm_id)`` of every train/dev query (text must not recur)."""
        super().__init__(records, cfg, slices=slices)
        # analyzed tokens -> owning target ("" = a train/dev query: blocks every test target)
        self._analyzed_owner: dict[tuple[str, ...], str] = {}
        for text, osm_id in blocked_queries:
            self._seen_texts.add(_casefold_key(text))
            self._seen_canon.setdefault(canonical_text(text), osm_id)
            tokens = analyzed(text)
            if tokens:
                self._analyzed_owner[tokens] = ""

    def _collides(self, text: str, key: str, canon: str, osm_id: str) -> bool:
        """Also reject a text whose tokens equal a train/dev text or another test target's (test only).

        Two queries of the same target may share tokens (e.g. K1 and its K3 transliteration). ``_fill``
        accepts every text for which this returns False, so the tokens are recorded here.
        """
        if super()._collides(text, key, canon, osm_id):
            return True
        tokens = analyzed(text)
        owner = self._analyzed_owner.setdefault(tokens, osm_id)
        return owner != osm_id

    # -- fitted generation ---------------------------------------------------------------------------------
    _STATE = (
        "drops",
        "quotas",
        "text_collisions",
        "_seen_texts",
        "_seen_canon",
        "_variants",
        "_analyzed_owner",
    )

    def _snapshot(self) -> dict[str, Any]:
        return {a: copy.deepcopy(getattr(self, a)) for a in self._STATE}

    def _restore(self, snap: dict[str, Any]) -> None:
        for a in self._STATE:
            setattr(self, a, copy.deepcopy(snap[a]))

    def fit_part(self, part: str, n_target: int, max_variants: int) -> list[Row]:
        """Largest ``n <= n_target`` for which every large K-type reaches its quota (dev-like K mix).

        The pools of unused targets are small, so asking for ``n_target`` would starve the K-types that run
        last. Bisection over ``n`` (each trial re-runs the part from the same starting state); the state after
        the call is that of the chosen run.
        """
        base = self._snapshot()
        fitted = [k for k in FITTED_KS if self.pools[part][k]]  # a K-type with an empty pool cannot be fitted

        def run(n: int) -> tuple[list[Row], bool]:
            self._restore(base)
            rows = self._generate_slice(part, n, max_variants)
            got = Counter(r["ktype"] for r in rows)
            return rows, all(got[k] >= self.quotas[part][k] for k in fitted)

        rows, ok = run(n_target)
        if ok:
            return rows
        lo, hi = 0, n_target  # lo: feasible (0 trivially), hi: infeasible
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if run(mid)[1]:
                lo = mid
            else:
                hi = mid
        rows, _ = run(lo)
        return rows


def assign_test_parts(
    records: list[Record], train_dev_target_ids: Iterable[str], heldout: Iterable[str]
) -> dict[str, str]:
    """``osm_id -> part`` for the test: new / heldout targets, or excluded (train/dev target or its twin)."""
    held = set(heldout)
    groups = build_groups(records)
    banned = {groups[i] for i in set(train_dev_target_ids) if i in groups}
    out: dict[str, str] = {}
    for r in records:
        if groups[r["osm_id"]] in banned:
            out[r["osm_id"]] = PART_EXCLUDED
        elif r["municipality"] in held:
            out[r["osm_id"]] = PART_HELDOUT
        else:
            out[r["osm_id"]] = PART_NEW
    return out


def _key_row(qid: str, row: Row, part: str) -> Row:
    return {
        "id": qid,
        "lat": row["lat"],
        "lon": row["lon"],
        "osm_id": row["osm_id"],
        "part": part,
        "ktype": row["ktype"],
        "edits": row["edits"],
        "municipality": row["municipality"],
        "settlement": row["settlement"],
        "slice": part,
        "target_had_number": row["target_had_number"],
    }


def real_rows(real: list[Row], real_key: list[Row]) -> list[Row]:
    """Join ``real.jsonl`` and ``real_key.jsonl`` on id (every query needs a key and vice versa)."""
    keys = {k["id"]: k for k in real_key}
    if len(keys) != len(real_key) or len({q["id"] for q in real}) != len(real):
        raise ValueError("duplicate ids in the real set")
    if {q["id"] for q in real} != set(keys):
        raise ValueError("real.jsonl and real_key.jsonl ids differ")
    out = []
    for q in real:  # file order
        k = keys[q["id"]]
        out.append(
            {
                "text": q["text"],
                "lat": float(k["lat"]),
                "lon": float(k["lon"]),
                "osm_id": k.get("osm_id"),
                "ktype": None,
                "edits": [],
                "municipality": k.get("municipality"),
                "settlement": k.get("settlement"),
                "target_had_number": None,
                "real_id": q["id"],
                "kind": k.get("kind"),
                "source": k.get("source"),
            }
        )
    return out


def build_test_set(
    records: list[Record],
    train_q: list[Row],
    train_key: list[Row],
    dev_q: list[Row],
    dev_key: list[Row],
    real: list[Row],
    real_key: list[Row],
    cfg: TestConfig,
) -> TestSet:
    """Generate the whole test set in memory: queries (id, text) and keys, ids opaque and shuffled."""
    if not 0 <= cfg.n_heldout <= cfg.n_generated:
        raise ValueError("n_heldout must be between 0 and n_generated")
    target_by_id = {k["id"]: k["osm_id"] for k in (*train_key, *dev_key)}
    blocked = [(q["text"], target_by_id[q["id"]]) for q in (*train_q, *dev_q)]
    slices = assign_test_parts(records, target_by_id.values(), cfg.heldout)
    gcfg = GenConfig(seed=cfg.seed, heldout=cfg.heldout, max_variants=cfg.max_variants)
    gen = TestGenerator(records, gcfg, slices, blocked)

    gen_rows: list[tuple[Row, str]] = []
    for part, n in ((PART_HELDOUT, cfg.n_heldout), (PART_NEW, cfg.n_generated - cfg.n_heldout)):
        gen_rows += [(r, part) for r in gen.fit_part(part, n, cfg.max_variants)]
    real_joined = real_rows(real, real_key)

    items = [(r, p) for r, p in gen_rows] + [(r, PART_REAL) for r in real_joined]
    random.Random(derive_seed(cfg.seed, "shuffle", "test")).shuffle(items)
    queries: list[Row] = []
    keys: list[Row] = []
    for i, (row, part) in enumerate(items, start=1):
        qid = f"t{i:05d}"
        queries.append({"id": qid, "text": row["text"]})
        key = _key_row(qid, row, part)
        if part == PART_REAL:
            key.update({"real_id": row["real_id"], "kind": row["kind"], "source": row["source"]})
        keys.append(key)

    by_id = {r["osm_id"]: r for r in records}
    leakage = check_test_leakage(
        records, by_id, train_q, train_key, dev_q, dev_key, queries, keys, cfg.heldout
    )
    train_dev_analyzed = {analyzed(q["text"]) for q in (*train_q, *dev_q)}
    n_real_coll = sum(analyzed(r["text"]) in train_dev_analyzed for r in real_joined)
    gen_analyzed = {analyzed(q["text"]) for q, k in zip(queries, keys, strict=True) if k["part"] != PART_REAL}
    n_real_gen = sum(analyzed(r["text"]) in gen_analyzed for r in real_joined)
    pool_targets = {
        p: len({r["osm_id"] for k in gen.pools[p] for r in gen.pools[p][k]}) for p in (PART_NEW, PART_HELDOUT)
    }
    return TestSet(
        queries=queries,
        keys=keys,
        leakage=leakage,
        pools={p: {k: len(v) for k, v in gen.pools[p].items()} for p in (PART_NEW, PART_HELDOUT)},
        pool_targets=pool_targets,
        quotas={p: dict(q) for p, q in gen.quotas.items()},
        drops={p: {k: Counter(c) for k, c in d.items()} for p, d in gen.drops.items()},
        text_collisions=gen.text_collisions,
        n_real_text_collisions=n_real_coll,
        n_real_generated_dups=n_real_gen,
    )


def check_test_leakage(
    records: list[Record],
    by_id: dict[str, Record],
    train_q: list[Row],
    train_key: list[Row],
    dev_q: list[Row],
    dev_key: list[Row],
    test_q: list[Row],
    test_key: list[Row],
    heldout: Iterable[str] = HELDOUT_MUNICIPALITIES,
) -> list[tuple[str, bool, str]]:
    """Leakage and consistency checks on the final test files: ``(name, passed, detail)`` each."""
    held = set(heldout)
    res: list[tuple[str, bool, str]] = []
    gen_keys = [k for k in test_key if k["part"] != PART_REAL]
    test_ids = {k["osm_id"] for k in gen_keys}
    train_ids = {k["osm_id"] for k in train_key}
    dev_ids = {k["osm_id"] for k in dev_key}

    n = len(test_ids & train_ids)
    res.append(("no test target is a train target", n == 0, f"{n} shared of {len(test_ids)} test targets"))
    n = len(test_ids & dev_ids)
    res.append(("no test target is a dev target", n == 0, f"{n} shared"))

    groups = build_groups(records)
    banned = {groups[i] for i in train_ids | dev_ids if i in groups}
    n = sum(groups[i] in banned for i in test_ids)
    res.append(("no test target is in a twin group with a train/dev target", n == 0, f"{n} in such groups"))

    tokens_td = {analyzed(q["text"]): q["id"] for q in (*train_q, *dev_q)}
    eq = [
        q["id"]
        for q, k in zip(test_q, test_key, strict=True)
        if k["part"] != PART_REAL and analyzed(q["text"]) in tokens_td
    ]
    res.append(
        ("no generated test query text equals a train/dev text (after analyze)", not eq, f"{len(eq)} equal")
    )
    cf_td = {_casefold_key(q["text"]) for q in (*train_q, *dev_q)}
    n = sum(
        _casefold_key(q["text"]) in cf_td
        for q, k in zip(test_q, test_key, strict=True)
        if k["part"] != PART_REAL
    )
    res.append(("no generated test query text equals a train/dev text (casefolded)", n == 0, f"{n} equal"))

    held_bad = [k["id"] for k in gen_keys if (k["part"] == PART_HELDOUT) != (k["municipality"] in held)]
    res.append(
        (
            "heldout part == held-out municipality (generated rows)",
            not held_bad,
            f"{len(held_bad)} mismatches",
        )
    )
    held_dev = [k["id"] for k in gen_keys if k["part"] == PART_HELDOUT and k["osm_id"] in dev_ids]
    res.append(("no held-out test target is a dev target", not held_dev, f"{len(held_dev)} found"))

    ids_q = [q["id"] for q in test_q]
    same = ids_q == [k["id"] for k in test_key] and len(set(ids_q)) == len(ids_q)
    res.append(
        ("query ids and key ids match 1:1 (same order, unique)", same, f"{len(test_q)} / {len(test_key)}")
    )
    bad = sum(
        1
        for k in gen_keys
        if k["osm_id"] not in by_id
        or by_id[k["osm_id"]]["lat"] != k["lat"]
        or by_id[k["osm_id"]]["lon"] != k["lon"]
    )
    res.append(("every generated key lat/lon equals its target record", bad == 0, f"{bad} mismatches"))
    owners: dict[tuple[str, ...], set[str]] = {}
    for q, k in zip(test_q, test_key, strict=True):
        if k["part"] != PART_REAL:
            owners.setdefault(analyzed(q["text"]), set()).add(k["osm_id"])
    dup = sum(len(v) > 1 for v in owners.values())
    res.append(
        (
            "no two different generated targets share a test query text (after analyze)",
            dup == 0,
            f"{dup} shared texts",
        )
    )
    real_tok = Counter(
        analyzed(q["text"]) for q, k in zip(test_q, test_key, strict=True) if k["part"] == PART_REAL
    )
    res.append(
        (
            "no real test query text repeats another real text",
            max(real_tok.values(), default=1) == 1,
            "real rows are checked against each other only",
        )
    )
    n_far = sum(
        1
        for k in test_key
        if k["part"] == PART_REAL and not (41.8 < k["lat"] < 42.2 and 21.2 < k["lon"] < 21.7)
    )
    res.append(("real rows have coordinates inside the Skopje bounding box", n_far == 0, f"{n_far} outside"))
    return res


def real_overlap_with_train_dev(
    test_key: list[Row], train_key: list[Row], dev_key: list[Row], radius_m: float = 5.0
) -> int:
    """Informational: real rows within ``radius_m`` of a train/dev target point (not a leak rule)."""
    pts = {(k["lat"], k["lon"]) for k in (*train_key, *dev_key)}
    n = 0
    for k in test_key:
        if k["part"] == PART_REAL and any(haversine_m(k["lat"], k["lon"], a, b) <= radius_m for a, b in pts):
            n += 1
    return n


def _table(header: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def render_readme(
    ts: TestSet,
    cfg: TestConfig,
    hashes: dict[str, str],
    n_records: int,
    n_real_near_train_dev: int,
) -> str:
    """TEST_README.md text (no timestamps and no seed, so reruns are byte-identical)."""
    keys = ts.keys
    parts = [PART_NEW, PART_HELDOUT, PART_REAL]
    ks = [k for k in ("K1", "K2", "K3", "K4", "K5", "K6", "K7")]
    by_pk = Counter((k["part"], k["ktype"] or "-") for k in keys)
    rows = []
    for p in parts:
        n = sum(1 for k in keys if k["part"] == p)
        rows.append([p, n, *[by_pk[(p, k)] for k in ks], by_pk[(p, "-")]])
    rows.append(
        [
            "total",
            len(keys),
            *[sum(by_pk[(p, k)] for p in parts) for k in ks],
            sum(by_pk[(p, "-")] for p in parts),
        ]
    )
    k_table = _table(["part", "n", *ks, "no K"], rows)

    munis = sorted({k["municipality"] or "?" for k in keys})
    by_pm = Counter((k["part"], k["municipality"] or "?") for k in keys)
    m_table = _table(
        ["municipality", *parts, "total"],
        [[m, *[by_pm[(p, m)] for p in parts], sum(by_pm[(p, m)] for p in parts)] for m in munis],
    )
    pool_rows = [[p, ts.pool_targets[p], *[ts.pools[p][k] for k in ks]] for p in (PART_NEW, PART_HELDOUT)]
    pool_table = _table(["part", "eligible targets", *ks], pool_rows)
    quota_rows = [
        [
            p,
            *[f"{by_pk[(p, kk)]}/{ts.quotas.get(p, {}).get(kk, 0)}" for kk in ks],
        ]
        for p in (PART_HELDOUT, PART_NEW)
    ]
    quota_table = _table(["part", *ks], quota_rows)
    drop_rows = []
    for p in (PART_HELDOUT, PART_NEW):
        for kk in ks:
            c = ts.drops.get(p, {}).get(kk)
            if c:
                drop_rows.append([p, kk, ", ".join(f"{r}={n}" for r, n in sorted(c.items()))])
    drop_table = _table(["part", "K", "dropped candidates"], drop_rows) if drop_rows else "(none)"
    leak = "\n".join(f"- [{'PASS' if ok else 'FAIL'}] {name}: {detail}" for name, ok, detail in ts.leakage)
    hash_table = _table(["file", "sha256"], [[f, h] for f, h in sorted(hashes.items())])
    n_gen = sum(1 for k in keys if k["part"] != PART_REAL)
    n_real = len(keys) - n_gen
    return f"""# Hidden test set (private; do not publish)

Built by `scripts/make_test_set.py` from the public generator rules and a secret seed (kept in
`secret/test_seed.txt`, not recorded here). Data (c) of Predlog.md 3.3 plus generated parts (a) and (b).
Gazetteer: {n_records} records. Generated target: {cfg.n_generated} (held-out {cfg.n_heldout}); got {n_gen}.
(c) real rows are read from `data/real/` at assembly time ({n_real} now).

## Composition (queries per part and K-type)

{k_table}

("no K" = real subset, no generator K-type.) Parts: `new` = new targets, `heldout` = held-out
municipality ({", ".join(cfg.heldout)}) targets not used in dev, `real` = hand-collected subset.

## Municipality by part

{m_table}

## Pools (targets eligible for each K-type, before the ambiguity filter)

{pool_table}

K-types overlap (one record can be eligible for several), and each target gets at most {cfg.max_variants}
quer{"y" if cfg.max_variants == 1 else "ies"}; the pool of unused targets is the limit, not the quota.

## Accepted queries / planned quota

{quota_table}

Quotas are those of the largest part size at which every large K-type (K1, K2, K3, K5, K6) fills its quota
(`TestGenerator.fit_part`), so the K mix follows the dev proportions. K4 and K7 get at most 5% each and what
their (very small, mostly used by train/dev) pools allow after the ambiguity filter.

## Candidates dropped by the generator

{drop_table}

## Leakage and consistency checks

{leak}

Real rows within 5 m of a train/dev target point (information only): {n_real_near_train_dev}.
Real texts equal to a train/dev text after analyze: {ts.n_real_text_collisions} (information only: the real
subset is collected by hand and is not altered; the generated parts have 0 such texts).
Real texts equal to a generated test text after analyze: {ts.n_real_generated_dups} (information only).

## How to evaluate

Unzip `submission_public.zip` and `submission_teacher_only.zip` into the same folder. It then holds
`reference/`, `data/`, `input/` (the competition input: `queries.jsonl` + `gazetteer/`) and `key.jsonl`.

Reference solution (only Python is needed):

    python reference/geocode.py --input input --output out
    python reference/score.py out/predictions.jsonl key.jsonl

or with Docker:

    docker build -f reference/Dockerfile -t r1-reference .
    docker run --rm --network none -v "<folder>/input:/input:ro" -v "<folder>/out:/output" r1-reference
    python reference/score.py out/predictions.jsonl key.jsonl

On this test set the reference scores **b = 0.9229** (824 queries). A team's solution is run the same way
(mount `input/` as `/input`) and scored with the same `score.py` command.

## sha256 of the files

{hash_table}
"""
