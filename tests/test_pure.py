"""PureRetriever, the pure mode of geoloc.predict, determinism and robustness."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from geoloc import predict
from geoloc.io import write_jsonl
from geoloc.retrieval import pure
from geoloc.retrieval.pure import LADDER, PureRetriever, top_k_indices

ROOT = Path(__file__).resolve().parents[1]


def rec(
    osm_id,
    kind="address",
    name=None,
    street=None,
    hn=None,
    muni="Центар",
    lat=42.0,
    lon=21.4,
    settlement="Скопје",
    **names,
):
    return {
        "osm_id": osm_id,
        "kind": kind,
        "names": {
            "name": name,
            "name:sq": None,
            "name:en": None,
            "old_name": None,
            "alt_name": None,
            **names,
        },
        "street": street,
        "housenumber": hn,
        "postcode": None,
        "settlement": settlement,
        "municipality": muni,
        "lat": lat,
        "lon": lon,
    }


GAZ = [
    rec("node/1", street="Партизански одреди", hn="15", muni="Карпош", lat=42.00, lon=21.40),
    rec("node/2", street="Партизански одреди", hn="15а", muni="Карпош", lat=42.01, lon=21.41),
    rec("node/3", street="Партизански одреди", hn="17", muni="Карпош", lat=42.02, lon=21.42),
    rec("node/4", street="Илинденска", hn="3", muni="Центар", lat=42.03, lon=21.43),
    rec("node/5", "poi", name="Рамстор", street="Илинденска", hn="9", muni="Центар", lat=42.04, lon=21.44),
    rec("node/6", "poi", name="ОУ Гоце Делчев", muni="Чаир", lat=42.05, **{"name:en": "Goce Delchev School"}),
    rec(
        "way/7", "street", name="Костурски Херои", street="Костурски Херои", muni="Центар", lat=42.06,
        old_name="29. Ноември", **{"name:sq": "Heronjte e Kosturit"},
    ),
    rec("node/8", street="Костурски Херои", hn="12", muni="Центар", lat=42.07, lon=21.47),
    rec("way/9", "street", name="Улица 14", street="Улица 14", muni="Кисела Вода", settlement="Драчево"),
    rec("node/10", street="Улица 14", hn="12", muni="Кисела Вода", lat=42.09, settlement="Драчево"),
    rec("node/11", street="Улица 3", hn="12", muni="Кисела Вода", lat=42.10, settlement="Драчево"),
]  # fmt: skip


@pytest.fixture(scope="module")
def retriever() -> PureRetriever:
    return PureRetriever.build(GAZ)


def top(r: PureRetriever, text: str) -> str | None:
    c = r.search_batch([text], 1)[0]
    return r.records[c[0].index]["osm_id"] if c else None


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("ул. Партизански одреди бр. 17, Скопје", "node/3"),
        ("Партизански одреди 15 а", "node/2"),  # the number letter is glued to the number
        ("Партизански одреди 15", "node/1"),
        ("ul. Partizanski odredi 17 Karposh", "node/3"),  # Latin script, official digraph
        ("Партизанксии одреди 17", "node/3"),  # typo: handled by the n-gram scorer
        ("Рамстор, Скопје", "node/5"),
        ("Goce Delchev", "node/6"),  # name:en alias
        ("29. Ноември 12", "node/8"),  # old street name, propagated from the street record to the address
        ("Heronjte e Kosturit 12, Shkup", "node/8"),  # Albanian street alias + Shkup -> skopje
        ("Улица 14 12 Драчево", "node/10"),  # numbered village street, "улица 14" joined token
        ("Улица 3 12 Драчево", "node/11"),
    ],
)
def test_top1(retriever: PureRetriever, query: str, expected: str) -> None:
    assert top(retriever, query) == expected


def test_place_alias_disambiguates_albanian_municipality() -> None:
    gaz = [
        rec("node/a", street="Илинденска", hn="3", muni="Центар", lat=1.0),
        rec("node/b", street="Илинденска", hn="3", muni="Карпош", lat=2.0),
    ]
    r = PureRetriever.build(gaz)
    assert top(r, "Rr. Ilindenska 3, Qendër") == "node/a"
    assert top(r, "Ilindenska 3 Karposh") == "node/b"


def test_candidates_are_sorted_with_components_and_ties_go_to_row_order() -> None:
    gaz = [rec(f"node/{i}", street="Македонија", hn=str(i), lat=42.0 + i * 1e-4) for i in range(5)]
    gaz.append(rec("node/dup", street="Македонија", hn="0", lat=43.0))  # identical to node/0
    r = PureRetriever.build(gaz)
    cands = r.search_batch(["Македонија 0"], 10)[0]
    assert [c.index for c in cands[:2]] == [0, 5]  # tie: gazetteer row order
    assert cands[0].score == cands[1].score == pytest.approx(1.0)
    scores = [c.score for c in cands]
    assert scores == sorted(scores, reverse=True)
    assert cands[0].bm25 > 0 and 0 < cands[0].ngram <= 1.0 + 1e-6
    assert len(r.search_batch(["Македонија"], 3)[0]) == 3


def test_fusion_formula(retriever: PureRetriever) -> None:
    bm = np.array([[2.0, 1.0, 0.0], [0.0, 0.0, 0.0]])
    ng = np.array([[0.5, 1.0, 0.0], [0.0, 0.0, 0.7]], dtype=np.float32)
    f = retriever.fuse(bm, ng, alpha=0.25)
    np.testing.assert_allclose(f[0], [0.75 * 1.0 + 0.25 * 0.5, 0.75 * 0.5 + 0.25 * 1.0, 0.0])
    np.testing.assert_allclose(f[1], [0.0, 0.0, 0.25 * 1.0])
    np.testing.assert_allclose(retriever.fuse(bm, None)[0], [1.0, 0.5, 0.0])


def test_nothing_matches_returns_no_candidates(retriever: PureRetriever) -> None:
    assert retriever.search_batch(["qqqq", "", None, "!!!", "бб", "ул."], 5) == [[]] * 6
    assert retriever.predict("zzzz") is None


def test_batch_equals_single_and_is_chunk_invariant(retriever: PureRetriever, monkeypatch) -> None:
    qs = ["Партизански одреди 17", "Рамстор", "29. Ноември 12", "qqq", "Илинденска 3", "Улица 14 12"] * 3
    single = [retriever.search_batch([q], 5)[0] for q in qs]
    assert retriever.search_batch(qs, 5) == single
    monkeypatch.setattr(pure, "BATCH_SIZE", 4)
    assert retriever.search_batch(qs, 5) == single


def test_top_k_indices_ordering_and_ties() -> None:
    s = np.array([0.0, 0.5, 0.9, 0.5, 0.5, 0.0, 0.9])
    assert top_k_indices(s, 2).tolist() == [2, 6]
    assert top_k_indices(s, 3).tolist() == [2, 6, 1]  # 3 candidates tie at 0.5, lowest row wins
    assert top_k_indices(s, 99).tolist() == [2, 6, 1, 3, 4]  # only strictly positive scores
    assert top_k_indices(np.zeros(4), 2).tolist() == []
    assert top_k_indices(np.zeros(0), 2).tolist() == []


def test_ranking_does_not_depend_on_coordinates() -> None:
    """Pure rule: the IR scorers see text only. Shuffled coordinates give identical rankings."""
    shuffled = copy.deepcopy(GAZ)
    for i, r in enumerate(shuffled):
        r["lat"], r["lon"] = 40.0 + 0.001 * (len(GAZ) - i), 20.0 - 0.001 * i
    a, b = PureRetriever.build(GAZ), PureRetriever.build(shuffled)
    qs = ["Партизански одреди 17", "Рамстор", "29. Ноември 12", "Улица 14 12 Драчево", "Goce Delchev"]
    assert a.search_batch(qs, 20) == b.search_batch(qs, 20)


def test_ladder_variants_build_and_d_is_default() -> None:
    assert set(LADDER) == {"A", "B", "C", "D"}
    a = PureRetriever.build(GAZ, variant="A")
    assert a.ngram is None  # steps A-C are BM25F only
    assert top(a, "Партизански одреди 17") == "node/3"
    assert PureRetriever.build(GAZ).ngram is not None
    assert pure.DEFAULT_ALPHA == 0.3 and pure.DEFAULT_WEIGHTS["hn"] == 2.0


# ----------------------------------------------------------------------------------------------
# predict --mode pure
# ----------------------------------------------------------------------------------------------
def _input(tmp_path: Path, gaz: list[dict], queries: list[dict]) -> Path:
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", gaz)
    write_jsonl(inp / "queries.jsonl", queries)
    return inp


QUERIES = [
    {"id": "q1", "text": "ул. Партизански одреди бр. 17, Скопје"},
    {"id": "q2", "text": "Рамстор Илинденска"},
    {"id": "q3", "text": ""},
    {"id": 4, "text": "qqqq"},
    {"id": "q5", "text": "29. Ноември 12"},
    {"id": "q1", "text": "dup"},
]


def test_pure_mode_contract(tmp_path: Path) -> None:
    inp = _input(tmp_path, GAZ, QUERIES)
    stats = predict.run(inp, tmp_path / "out", "pure")
    rows = [
        json.loads(x)
        for x in (tmp_path / "out" / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["id"] for r in rows] == [
        "q1",
        "q2",
        "q3",
        4,
        "q5",
    ]  # input order, one per id, ids keep their type
    by = {r["id"]: r for r in rows}
    assert (
        by["q1"]["osm_id"] == "node/3" and by["q2"]["osm_id"] == "node/5" and by["q5"]["osm_id"] == "node/8"
    )
    centre = predict.city_centre(predict.load_gazetteer(inp / "gazetteer" / "gazetteer.jsonl"))
    assert (by["q3"]["lat"], by["q3"]["lon"]) == centre and (by[4]["lat"], by[4]["lon"]) == centre
    assert "osm_id" not in by["q3"] and stats.n_fallback_empty == 1 and stats.n_fallback_nomatch == 1
    assert stats.n_duplicates == 1


def test_default_cli_mode_matches_explicit_hybrid(tmp_path: Path) -> None:
    inp = _input(tmp_path, GAZ, QUERIES)
    assert predict.main(["--input", str(inp), "--output", str(tmp_path / "a")]) == 0
    assert predict.main(["--input", str(inp), "--output", str(tmp_path / "b"), "--mode", "hybrid"]) == 0
    assert (tmp_path / "a" / "predictions.jsonl").read_bytes() == (
        tmp_path / "b" / "predictions.jsonl"
    ).read_bytes()


def test_pure_mode_survives_a_poisoned_query_batch(tmp_path: Path, monkeypatch) -> None:
    """A batch that raises is retried query by query; only the failing query gets the fallback."""
    inp = _input(tmp_path, GAZ, QUERIES)
    real = PureRetriever.search_batch

    def flaky(self, texts, k=50):
        if len(texts) > 1 or texts[0] == "Рамстор Илинденска":
            raise RuntimeError("boom")
        return real(self, texts, k)

    monkeypatch.setattr(PureRetriever, "search_batch", flaky)
    stats = predict.run(inp, tmp_path / "out", "pure")
    rows = {
        r["id"]: r
        for r in map(
            json.loads, (tmp_path / "out" / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    assert rows["q1"]["osm_id"] == "node/3" and "osm_id" not in rows["q2"]
    assert stats.n_fallback_error == 1


def test_pure_mode_robust_to_gazetteer_oddities(tmp_path: Path) -> None:
    """No tags/members, duplicate per-way street records, an int housenumber, missing or odd values."""
    gaz = [{k: v for k, v in r.items() if k not in ("tags", "members")} for r in GAZ]
    gaz += [copy.deepcopy(GAZ[6]) for _ in range(3)]  # the same street as several ways
    int_hn = rec("node/int", street="Илинденска", hn=9, lat=42.5, lon=21.5)
    int_hn["housenumber"] = 77  # an int, not a string
    gaz.append(int_hn)
    gaz.append({"osm_id": "node/bare", "kind": "weird", "lat": 42.6, "lon": 21.6})
    odd = {
        "osm_id": "node/odd",
        "kind": "poi",
        "names": {"name": 5, "old_name": None, "x": ["y"]},
        "street": 3,
    }
    gaz.append({**odd, "settlement": None, "municipality": None, "lat": 42.7, "lon": 21.7})
    texts = ["Илинденска 77", "Костурски Херои 12", "29. Ноември 12"]
    inp = _input(tmp_path, gaz, [{"id": f"t{i}", "text": t} for i, t in enumerate(texts)])
    predict.run(inp, tmp_path / "out", "pure")
    rows = {
        r["id"]: r
        for r in map(
            json.loads, (tmp_path / "out" / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    assert [rows[f"t{i}"]["osm_id"] for i in range(3)] == ["node/int", "node/8", "node/8"]


def test_pure_mode_empty_gazetteer_and_queries(tmp_path: Path) -> None:
    inp = _input(tmp_path, [], [{"id": "a", "text": "x"}])
    predict.run(inp, tmp_path / "o1", "pure")
    row = json.loads((tmp_path / "o1" / "predictions.jsonl").read_text(encoding="utf-8"))
    assert (row["lat"], row["lon"]) == predict.FALLBACK_CONSTANT
    inp2 = _input(tmp_path / "x", GAZ, [])
    predict.run(inp2, tmp_path / "o2", "pure")
    assert (tmp_path / "o2" / "predictions.jsonl").read_text(encoding="utf-8") == ""


def _cli(inp: Path, out: Path, hashseed: str) -> bytes:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONHASHSEED": hashseed}
    subprocess.run(
        [sys.executable, "-m", "geoloc.predict", "--input", str(inp), "--output", str(out), "--mode", "pure"],
        env=env, capture_output=True, check=True,
    )  # fmt: skip
    return (out / "predictions.jsonl").read_bytes()


def test_two_runs_give_identical_bytes_across_hash_seeds(tmp_path: Path) -> None:
    gaz = GAZ + [
        rec(f"node/x{i}", street=f"Улица {i % 7}", hn=str(i), muni="Бутел", lat=42.2 + i * 1e-4)
        for i in range(60)
    ]
    texts = ["Улица 3 5", "Партизански одреди 17", "Illindenska 3", "Рамстор", "Rr. Ilindenit 3 Qendër"]
    texts += ["29 Ноември 12", "x"]
    queries = [{"id": f"q{i}", "text": t} for i, t in enumerate(texts * 4)]
    inp = _input(tmp_path, gaz, queries)
    a = _cli(inp, tmp_path / "o1", "0")
    b = _cli(inp, tmp_path / "o2", "12345")
    assert a == b and a.count(b"\n") == len(queries)


def test_ngram_build_failure_degrades_to_bm25f_only() -> None:
    """House-number-only gazetteer: the n-gram vocabulary is empty; BM25F alone must still rank."""
    records = [
        {
            "osm_id": f"node/{i}",
            "kind": "address",
            "names": {},
            "street": None,
            "housenumber": str(n),
            "settlement": None,
            "municipality": None,
            "lat": 42.0 + i * 0.01,
            "lon": 21.4,
        }
        for i, n in enumerate((11, 22, 33))
    ]
    r = PureRetriever.build(records)
    assert r.ngram is None
    top = r.search_batch(["22"], k=1)[0]
    assert top and r.records[top[0].index]["housenumber"] == "22"
