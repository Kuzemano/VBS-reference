"""Tests for the hidden-test-set builder (synthetic gazetteer, fixed fake seed; never the real secret)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from geoloc.generate.generator import GenConfig, generate_all
from geoloc.generate.splits import build_groups
from geoloc.generate.testset import (
    PART_EXCLUDED,
    PART_HELDOUT,
    PART_NEW,
    PART_REAL,
    TestConfig,
    analyzed,
    assign_test_parts,
    build_test_set,
    check_test_leakage,
    real_rows,
)
from geoloc.io import read_jsonl, write_jsonl
from scripts import make_test_set as cli

FAKE_SEED = 424242
DEG = 111_195.0
FIRST = ["Христо", "Гоце", "Мице", "Васил", "Никола", "Јане", "Димитар", "Благоја"]
LAST = ["Ботев", "Делчев", "Рацин", "Главинов", "Вапцаров", "Сандански", "Миладинов", "Стоилов"]
HELD = "Гази Баба"


def _rec(
    osm_id: str,
    kind: str,
    street: str | None,
    hn: str | None,
    name: str | None,
    n: float,
    e: float,
    muni: str,
):
    return {
        "osm_id": osm_id,
        "kind": kind,
        "names": {
            "name": name or f"{street} {hn}",
            "name:sq": None,
            "name:en": None,
            "old_name": None,
            "alt_name": None,
        },
        "street": street,
        "housenumber": hn,
        "postcode": "1000",
        "settlement": "Скопје",
        "municipality": muni,
        "lat": 42.0 + n / DEG,
        "lon": 21.4 + e / (DEG * 0.743),
        "tags": {},
    }


def synthetic_gazetteer() -> list[dict[str, Any]]:
    """64 streets (16 in the held-out municipality), 6 addresses each 300 m apart, a POI per 2 addresses."""
    out = []
    streets = [f"{a} {b}" for a in FIRST for b in LAST]
    for si, street in enumerate(streets):
        muni = HELD if si % 4 == 0 else "Центар"
        east = si * 1000.0
        for i in range(1, 7):
            out.append(
                _rec(
                    f"node/{si * 100 + i}",
                    "address",
                    street,
                    str(i),
                    None,
                    i * 300.0,
                    east,
                    muni,
                )
            )
            if i % 2:
                out.append(
                    _rec(
                        f"node/{si * 100 + 50 + i}",
                        "poi",
                        street,
                        str(i),
                        f"Кафе {street.split()[1]}{i}x{si}",
                        i * 300.0 + 40,
                        east + 20,
                        muni,
                    )
                )
    return sorted(out, key=lambda r: r["osm_id"])


@pytest.fixture(scope="module")
def world() -> dict[str, Any]:
    recs = synthetic_gazetteer()
    out = generate_all(recs, GenConfig(seed=7, n_train=150, n_dev=40, n_heldout=8, max_variants=1))
    return {"recs": recs, "out": out}


def _real(n: int) -> tuple[list[dict], list[dict]]:
    qs = [{"id": f"real{i:04d}", "text": f"ул. Пример {i} бр.{i}, Скопје"} for i in range(1, n + 1)]
    ks = [
        {
            "id": f"real{i:04d}",
            "lat": 42.0 + i / 1000,
            "lon": 21.4,
            "municipality": "Центар",
            "kind": "office",
            "source": "x",
        }
        for i in range(1, n + 1)
    ]
    return qs, ks


def _build(world: dict[str, Any], seed: int = FAKE_SEED, n_real: int = 5, **kw: Any):
    out = world["out"]
    real, real_key = _real(n_real)
    cfg = TestConfig(seed=seed, n_generated=60, n_heldout=12, max_variants=kw.pop("max_variants", 2), **kw)
    return build_test_set(
        world["recs"], out.train_queries, out.train_keys, out.dev_queries, out.dev_keys, real, real_key, cfg
    )


def test_parts_exclude_train_dev_targets_and_twins(world: dict[str, Any]) -> None:
    out, recs = world["out"], world["recs"]
    used = {k["osm_id"] for k in (*out.train_keys, *out.dev_keys)}
    parts = assign_test_parts(recs, used, (HELD,))
    groups = build_groups(recs)
    banned = {groups[i] for i in used}
    assert all(parts[i] == PART_EXCLUDED for i in used)
    for r in recs:
        i = r["osm_id"]
        assert (parts[i] == PART_EXCLUDED) == (groups[i] in banned)
        if parts[i] != PART_EXCLUDED:
            assert (parts[i] == PART_HELDOUT) == (r["municipality"] == HELD)
    assert Counter(parts.values())[PART_NEW] > 0 and Counter(parts.values())[PART_HELDOUT] > 0


def test_no_leakage_and_all_checks_pass(world: dict[str, Any]) -> None:
    ts = _build(world)
    assert ts.leakage and all(ok for _n, ok, _d in ts.leakage), ts.leakage
    out = world["out"]
    gen = [k for k in ts.keys if k["part"] != PART_REAL]
    assert len(gen) > 20
    used = {k["osm_id"] for k in (*out.train_keys, *out.dev_keys)}
    assert not {k["osm_id"] for k in gen} & used
    groups = build_groups(world["recs"])
    assert not {groups[k["osm_id"]] for k in gen} & {groups[i] for i in used}
    td_texts = {analyzed(q["text"]) for q in (*out.train_queries, *out.dev_queries)}
    queries = {q["id"]: q["text"] for q in ts.queries}
    assert not [k for k in gen if analyzed(queries[k["id"]]) in td_texts]
    assert all((k["part"] == PART_HELDOUT) == (k["municipality"] == HELD) for k in gen)


def test_leak_checker_detects_planted_leaks(world: dict[str, Any]) -> None:
    ts = _build(world)
    out, recs = world["out"], world["recs"]
    by_id = {r["osm_id"]: r for r in recs}

    def run(queries, keys):
        res = check_test_leakage(
            recs,
            by_id,
            out.train_queries,
            out.train_keys,
            out.dev_queries,
            out.dev_keys,
            queries,
            keys,
            (HELD,),
        )
        return {name: ok for name, ok, _d in res}

    assert all(run(ts.queries, ts.keys).values())
    # (1) a test key pointing at a train target
    keys = [dict(k) for k in ts.keys]
    i = next(n for n, k in enumerate(keys) if k["part"] == PART_NEW)
    keys[i]["osm_id"] = out.train_keys[0]["osm_id"]
    keys[i]["lat"], keys[i]["lon"] = out.train_keys[0]["lat"], out.train_keys[0]["lon"]
    res = run(ts.queries, keys)
    assert not res["no test target is a train target"]
    assert not res["no test target is in a twin group with a train/dev target"]
    # (2) a test query with a train text
    qs = [dict(q) for q in ts.queries]
    j = next(n for n, k in enumerate(ts.keys) if k["part"] != PART_REAL)
    qs[j]["text"] = out.train_queries[0]["text"]
    res = run(qs, ts.keys)
    assert not res["no generated test query text equals a train/dev text (after analyze)"]
    # (3) a dev target in the held-out part
    keys = [dict(k) for k in ts.keys]
    h = next(n for n, k in enumerate(keys) if k["part"] == PART_HELDOUT)
    dev_h = next(k for k in out.dev_keys if k["municipality"] == HELD)
    keys[h]["osm_id"] = dev_h["osm_id"]
    assert not run(ts.queries, keys)["no test target is a dev target"]


def test_deterministic_and_seed_dependent(world: dict[str, Any]) -> None:
    a, b = _build(world), _build(world)
    assert a.queries == b.queries and a.keys == b.keys
    c = _build(world, seed=FAKE_SEED + 1)
    assert [q["text"] for q in a.queries] != [q["text"] for q in c.queries]


def test_ids_are_opaque_and_parts_mixed(world: dict[str, Any]) -> None:
    ts = _build(world)
    n = len(ts.queries)
    assert [q["id"] for q in ts.queries] == [f"t{i:05d}" for i in range(1, n + 1)]
    assert set(ts.queries[0]) == {"id", "text"}
    parts = [k["part"] for k in ts.keys]
    assert set(parts) == {PART_NEW, PART_HELDOUT, PART_REAL}
    runs = 1 + sum(a != b for a, b in zip(parts, parts[1:], strict=False))
    assert runs > 10  # shuffled, not grouped by part
    assert {"id", "lat", "lon", "osm_id", "part", "ktype", "municipality"} <= set(ts.keys[0])


def test_generated_part_independent_of_real_rows(world: dict[str, Any]) -> None:
    few, many = _build(world, n_real=3), _build(world, n_real=9)

    def gen(ts):
        texts = {q["id"]: q["text"] for q in ts.queries}
        return sorted((texts[k["id"]], k["osm_id"], k["ktype"]) for k in ts.keys if k["part"] != PART_REAL)

    assert gen(few) == gen(many)
    assert sum(k["part"] == PART_REAL for k in many.keys) == 9


def test_k_mix_is_fitted_when_pools_are_small(world: dict[str, Any]) -> None:
    ts = _build(world, max_variants=1)
    got = Counter(k["ktype"] for k in ts.keys if k["part"] == PART_NEW)
    assert got["K1"] and got["K2"] and got["K3"]  # no K-type starved by the ones that run first


def test_real_rows_join_checks_ids() -> None:
    qs, ks = _real(3)
    assert [r["real_id"] for r in real_rows(qs, ks)] == ["real0001", "real0002", "real0003"]
    with pytest.raises(ValueError):
        real_rows(qs, ks[:2])
    with pytest.raises(ValueError):
        real_rows(qs + qs[:1], ks)


def test_cli_refuses_overwrite_keeps_seed_secret_and_is_reproducible(
    world: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = world["out"]
    qd, rd = tmp_path / "queries", tmp_path / "real"
    for name, rows in (
        ("train", out.train_queries),
        ("train_key", out.train_keys),
        ("dev", out.dev_queries),
        ("dev_key", out.dev_keys),
    ):
        write_jsonl(qd / f"{name}.jsonl", rows)
    real, real_key = _real(4)
    write_jsonl(rd / "real.jsonl", real)
    write_jsonl(rd / "real_key.jsonl", real_key)
    gaz = tmp_path / "gazetteer.jsonl"
    write_jsonl(gaz, world["recs"])
    seed_file, dest = tmp_path / "secret" / "seed.txt", tmp_path / "secret" / "test"
    args = [
        "--gazetteer", str(gaz), "--queries-dir", str(qd), "--real-dir", str(rd), "--out-dir", str(dest),
        "--seed-file", str(seed_file), "--n-generated", "60", "--n-heldout", "12", "--max-variants", "2",
    ]  # fmt: skip
    assert cli.main(args) == 0
    seed = seed_file.read_text(encoding="utf-8").strip()
    assert seed.isdigit()
    printed = capsys.readouterr()
    assert seed not in printed.out + printed.err
    assert seed not in (dest / "TEST_README.md").read_text(encoding="utf-8")
    first = {
        p.name: cli.sha256_file(p)
        for p in (dest / "queries.jsonl", dest / "key.jsonl", dest / "TEST_README.md")
    }
    assert cli.main(args) == 2  # exists, no --force
    assert cli.main([*args, "--force"]) == 0
    again = {
        p.name: cli.sha256_file(p)
        for p in (dest / "queries.jsonl", dest / "key.jsonl", dest / "TEST_README.md")
    }
    assert first == again
    assert seed_file.read_text(encoding="utf-8").strip() == seed  # the seed is created once, never replaced
    assert (dest / "input" / "queries.jsonl").read_bytes() == (dest / "queries.jsonl").read_bytes()
    assert (dest / "input" / "gazetteer" / "gazetteer.jsonl").read_bytes() == gaz.read_bytes()
    keys = read_jsonl(dest / "key.jsonl")
    assert json.dumps(keys[0], ensure_ascii=False)  # readable by the evaluator
