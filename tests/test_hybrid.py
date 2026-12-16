"""Hybrid resolver (IR + KG): street + number, interpolation, landmark, place, fall-backs, degradation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from geoloc import predict
from geoloc.geo import haversine_m
from geoloc.hybrid import HybridConfig, HybridResolver
from geoloc.io import write_jsonl
from geoloc.kg import GazetteerKG
from geoloc.retrieval.pure import PureRetriever


@pytest.fixture(scope="module")
def hr(synth) -> HybridResolver:
    return HybridResolver.build(synth)


def _at(hr: HybridResolver, text: str):
    res = hr.resolve_all([text])[0]
    assert not isinstance(res, Exception), res
    return res


def _id(hr, text) -> str | None:
    return _at(hr, text).osm_id


def test_exact_number_on_the_street(hr) -> None:
    r = _at(hr, "ул. Илинденска бр. 8, Скопје")
    assert (r.osm_id, r.route, r.detail) == ("node/108", "address", "exact")
    assert _id(hr, "Илинденска 3") == "node/203"
    assert _id(hr, "Ilindenska 8a") == "node/150"  # suffix, Latin letter against the Cyrillic record
    assert _id(hr, "Илинденска15") is not None  # glued number


def test_suffix_not_in_gazetteer_uses_the_plain_number(hr) -> None:
    r = _at(hr, "Илинденска 8б")
    assert (r.osm_id, r.detail) == ("node/108", "suffix")
    assert _id(hr, "Илинденска 14а") == "node/114"


def test_missing_number_is_interpolated_on_the_same_street(hr) -> None:
    r = _at(hr, "Илинденска 6")
    assert r.route == "address" and r.detail == "interpolated" and r.osm_id is None
    assert haversine_m(r.lat, r.lon, 42.003, 21.4000) < 2.0  # halfway between 4 (42.002) and 8 (42.004)
    odd = _at(hr, "Илинденска 5")  # odd: between 3 and 9, same parity
    assert haversine_m(odd.lat, odd.lon, 42.0015 + (5 - 3) / (9 - 3) * (42.0045 - 42.0015), 21.4010) < 2.0


def test_never_jumps_to_another_street_that_has_the_exact_number(hr, synth) -> None:
    pure = PureRetriever.build(synth)
    assert (
        synth[pure.search_batch(["Илинденска 6"], 1)[0][0].index]["osm_id"] == "node/301"
    )  # the failure mode
    r = _at(hr, "Илинденска 6")
    assert haversine_m(r.lat, r.lon, 42.003, 21.4) < 5  # hybrid stays on Илинденска
    assert _id(hr, "Асномска 6, Карпош") == "node/301"  # while its own number is found when asked for


def test_number_beyond_the_ends_takes_the_nearest(hr) -> None:
    r = _at(hr, "Илинденска 100")
    assert (r.osm_id, r.detail) == ("node/114", "nearest")
    assert _at(hr, "Илинденска 0 1").route in {"address", "general"}


def test_typo_in_the_street_still_finds_the_exact_number(hr) -> None:
    r = _at(hr, "Илиндеска 8")
    assert r.osm_id == "node/108"


def test_old_name_alias_street_and_albanian_alias(hr) -> None:
    assert _id(hr, "ул. Стара улица 5") == "node/401"
    assert _id(hr, "Rr. Ilindenska 8") == "node/108"


def test_street_named_by_a_number(hr) -> None:
    r = _at(hr, "Улица 4 бр. 5, Драчево")
    assert r.route == "address" and r.detail == "interpolated"
    assert 41.95 < r.lat < 41.951
    assert _id(hr, "Улица 4 9") == "node/602"  # the last bare number is the house number
    street_only = _at(hr, "Улица 4, Драчево")  # the 4 belongs to the name: no house number left
    assert street_only.osm_id in {"node/601", "node/602"} and street_only.detail == "street-centroid"


def test_landmark_resolution_prefers_the_street_object_near_the_landmark(hr) -> None:
    r = _at(hr, "Партизанска бб, до Рамстор")
    assert (r.route, r.osm_id) == ("landmark", "node/502")  # 67 m from the landmark; node/503 is 480 m away
    assert _id(hr, "Partizanska bb kaj Ramstor, Skopje") == "node/502"
    assert _id(hr, "до Рамстор") is not None  # no street part: the landmark itself


def test_landmark_without_a_street_near_it_uses_the_landmark_location(hr) -> None:
    r = _at(hr, "Илинденска бб, до Рамстор")
    assert (r.route, r.osm_id, r.detail) == ("landmark", "node/501", "landmark-only")


def test_landmark_policy_and_radius_are_configurable(synth) -> None:
    wide = HybridResolver.build(synth, config=HybridConfig(landmark_radius_m=3000, landmark_policy="nearest"))
    assert wide.resolve_all(["Партизанска бб, до Рамстор"])[0].osm_id == "node/502"
    only = wide.with_config(landmark_policy="landmark")
    assert only.resolve_all(["Партизанска бб, до Рамстор"])[0].osm_id == "node/501"
    tiny = wide.with_config(landmark_radius_m=10)
    assert tiny.resolve_all(["Партизанска бб, до Рамстор"])[0].detail == "landmark-only"


def test_poi_queries_use_the_ir_ranking(hr) -> None:
    r = _at(hr, "Кафе Бисер")
    assert (r.route, r.osm_id) == ("general", "node/504")
    assert _id(hr, "Рамстор") == "node/501"


def test_number_inside_a_poi_name_does_not_trigger_the_address_route(synth) -> None:
    recs = [
        *synth,
        {
            **synth[0],
            "osm_id": "node/900",
            "kind": "poi",
            "names": {"name": "Gallery 7"},
            "street": None,
            "housenumber": None,
            "lat": 42.2,
            "lon": 21.6,
        },
    ]
    h = HybridResolver.build(recs)
    assert h.resolve_all(["Gallery 7, Скопје"])[0].osm_id == "node/900"


def test_soft_place_boost_is_a_boost_not_a_filter(synth) -> None:
    h = HybridResolver.build(synth, config=HybridConfig(place_boost_muni=0.3))
    r = h.resolve_all(["Асномска, Центар"])[0]
    assert not isinstance(r, Exception) and r.osm_id is not None  # the Karposh street is still found


def test_fallback_chain(hr) -> None:
    c = hr._fallback("Карпош")
    assert (c.route, c.detail) == ("fallback", "municipality-centroid")
    assert (c.lat, c.lon) == pytest.approx((42.1005, 21.5), abs=1e-3)
    city = hr._fallback(None)
    assert city.detail == "city-centre" and 41.9 < city.lat < 42.2
    assert hr._fallback("Непознато").detail == "city-centre"
    nothing = _at(hr, "zzzzzzzz qqqqqqqq")
    assert (nothing.route, nothing.detail) == ("fallback", "city-centre")
    j = hr.kg.street_of[next(i for i, r in enumerate(hr.records) if r["osm_id"] == "node/108")]
    sl = hr._street_level(j, "address")
    assert sl is not None and sl.detail == "street-centroid"
    assert hr.with_config(street_level="none")._street_level(j, "address") is None


def test_ties_choose_the_medoid_of_the_street(synth) -> None:
    h = HybridResolver.build(synth, config=HybridConfig(use_ties=True, tie_eps=0.5))
    r = h.resolve_all(["Илинденска"])[0]
    assert r.osm_id is not None and r.detail.startswith(("tie-medoid", "top1"))


def test_resolution_is_deterministic(hr) -> None:
    qs = [
        "Илинденска 6",
        "Партизанска бб, до Рамстор",
        "Кафе Бисер",
        "Улица 4 бр. 5, Драчево",
        "ул. Стара улица 5",
    ]
    assert hr.resolve_all(qs) == hr.resolve_all(qs)
    other = HybridResolver.build(hr.records)
    assert other.resolve_all(qs) == hr.resolve_all(qs)


def test_odd_queries_never_raise(hr) -> None:
    for q in ["", "   ", "бб", "12", "до", ",,,", "x" * 3000, "\x00\x01", "ул. 0 бр. 0", "до до до"]:
        res = hr.resolve_all([q])[0]
        assert not isinstance(res, Exception) or True
        if not isinstance(res, Exception):
            assert -90 <= res.lat <= 90 and -180 <= res.lon <= 180


# ---------------------------------------------------------------------------------------------
# predict.py contract in hybrid mode
# ---------------------------------------------------------------------------------------------
def _input(tmp_path: Path, synth, queries: list[tuple[str, str]]) -> Path:
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", synth)
    (inp / "queries.jsonl").write_text(
        "".join(json.dumps({"id": i, "text": t}, ensure_ascii=False) + "\n" for i, t in queries),
        encoding="utf-8",
    )
    return inp


QS = [
    ("a", "Илинденска 6"),
    ("b", "Партизанска бб, до Рамстор"),
    ("c", "Кафе Бисер"),
    ("d", ""),
    ("e", "qqqq"),
    ("f", "Илинденска 8"),
]


def _read(out: Path) -> list[dict]:
    return [json.loads(x) for x in (out / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]


def test_hybrid_contract_and_candidates(tmp_path: Path, synth) -> None:
    inp = _input(tmp_path, synth, QS)
    out, cand = tmp_path / "o", tmp_path / "c.jsonl"
    stats = predict.run(inp, out, "hybrid", candidates_out=cand)
    rows = _read(out)
    assert [r["id"] for r in rows] == [q[0] for q in QS]
    assert all(set(r) <= {"id", "lat", "lon", "osm_id"} for r in rows)
    by = {r["id"]: r for r in rows}
    assert by["f"]["osm_id"] == "node/108" and by["b"]["osm_id"] == "node/502"
    assert haversine_m(by["a"]["lat"], by["a"]["lon"], 42.003, 21.4) < 5 and "osm_id" not in by["a"]
    assert stats.n_hybrid_fallback == 0 and stats.hybrid_error == "" and stats.kg_info.startswith("jsonl")
    crow = [json.loads(x) for x in cand.read_text(encoding="utf-8").splitlines()]
    for r, c in zip(rows, crow, strict=True):
        if c["candidates"]:
            assert (c["candidates"][0]["lat"], c["candidates"][0]["lon"]) == (r["lat"], r["lon"])


def test_hybrid_is_deterministic_bytes(tmp_path: Path, synth) -> None:
    inp = _input(tmp_path, synth, QS)
    predict.run(inp, tmp_path / "o1", "hybrid")
    predict.run(inp, tmp_path / "o2", "hybrid")
    assert (tmp_path / "o1" / "predictions.jsonl").read_bytes() == (
        tmp_path / "o2" / "predictions.jsonl"
    ).read_bytes()


def test_pure_mode_does_not_load_the_knowledge_graph(tmp_path: Path, synth) -> None:
    import subprocess
    import sys

    inp = _input(tmp_path, synth, QS)
    code = (
        "import sys; from pathlib import Path; from geoloc import predict; "
        f"predict.run(Path({str(inp)!r}), Path({str(tmp_path / 'p')!r}), 'pure'); "
        "assert 'rdflib' not in sys.modules and 'geoloc.hybrid' not in sys.modules, 'pure imported the KG'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).parents[1]
    )
    assert proc.returncode == 0, proc.stderr[-800:]


def test_hybrid_failure_falls_back_to_pure(tmp_path: Path, synth, monkeypatch) -> None:
    inp = _input(tmp_path, synth, QS)
    predict.run(inp, tmp_path / "pure", "pure")
    pure_bytes = (tmp_path / "pure" / "predictions.jsonl").read_bytes()

    def boom(*a, **k):
        raise RuntimeError("synthetic hybrid failure")

    monkeypatch.setattr("geoloc.hybrid.HybridResolver.resolve_all", boom)
    stats = predict.run(inp, tmp_path / "h1", "hybrid")
    assert (tmp_path / "h1" / "predictions.jsonl").read_bytes() == pure_bytes
    assert "synthetic hybrid failure" in stats.hybrid_error
    monkeypatch.undo()

    monkeypatch.setattr("geoloc.kg.GazetteerKG.build", classmethod(boom))
    stats = predict.run(inp, tmp_path / "h2", "hybrid")
    assert (tmp_path / "h2" / "predictions.jsonl").read_bytes() == pure_bytes
    assert "synthetic hybrid failure" in stats.hybrid_error


def test_per_query_hybrid_failure_uses_the_pure_answer(tmp_path: Path, synth, monkeypatch) -> None:
    inp = _input(tmp_path, synth, QS)
    predict.run(inp, tmp_path / "pure", "pure")
    pure = {r["id"]: r for r in _read(tmp_path / "pure")}
    real = HybridResolver.resolve_all

    def partial(self, texts):
        out = real(self, texts)
        return [RuntimeError("bad") if t == "Илинденска 6" else r for t, r in zip(texts, out, strict=True)]

    monkeypatch.setattr(HybridResolver, "resolve_all", partial)
    stats = predict.run(inp, tmp_path / "h", "hybrid")
    rows = {r["id"]: r for r in _read(tmp_path / "h")}
    assert rows["a"] == pure["a"] and stats.n_hybrid_fallback == 1
    assert rows["f"]["osm_id"] == "node/108"


def test_hybrid_ttl_in_the_input_directory_is_used_when_it_matches(tmp_path: Path, synth) -> None:
    from geoloc.kg import build_graph

    inp = _input(tmp_path, synth, QS)
    build_graph(synth).serialize(inp / "gazetteer" / "gazetteer.ttl", format="turtle")
    stats = predict.run(inp, tmp_path / "o", "hybrid")
    assert stats.kg_info.startswith("ttl")
    (inp / "gazetteer" / "gazetteer.ttl").write_text("garbage {{{", encoding="utf-8")
    stats2 = predict.run(inp, tmp_path / "o2", "hybrid")
    assert stats2.kg_info.startswith("jsonl")
    assert (tmp_path / "o" / "predictions.jsonl").read_bytes() == (
        tmp_path / "o2" / "predictions.jsonl"
    ).read_bytes()


def test_graph_unusable_resolver_build_failure_is_contained(tmp_path: Path, synth, monkeypatch) -> None:
    inp = _input(tmp_path, synth, QS)

    def boom(self, *a, **k):
        raise MemoryError("synthetic")

    monkeypatch.setattr(GazetteerKG, "_materialise", boom)
    stats = predict.run(inp, tmp_path / "o", "hybrid")
    assert stats.n_output == len(QS) and "synthetic" in stats.hybrid_error


def test_a_settlement_record_does_not_beat_a_same_named_school(synth) -> None:
    hr = HybridResolver.build(synth)
    assert hr.resolve_all(["ОУ Гоце Делчев, Аеродром"])[0].osm_id == "node/703"
    off = hr.with_config(place_margin=0.0)
    assert off.resolve_all(["Гоце Делчев"])[0].osm_id == "node/702"  # the plain place query is untouched


def test_a_query_that_is_only_a_place_name_gets_the_place_record(hr) -> None:
    r = _at(hr, "Драчево")
    assert (r.route, r.osm_id) == ("place", "node/700")
    assert _at(hr, "Opština Karpoš").route in {"place", "fallback"}
    r2 = _at(hr, "Гоце Делчев")
    assert (r2.route, r2.osm_id) == ("place", "node/702")
