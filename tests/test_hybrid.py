"""Hybrid resolver (IR + KG): street + number, interpolation, landmark, place, fall-backs, degradation."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from geoloc import predict
from geoloc.geo import haversine_m
from geoloc.hybrid import HybridConfig, HybridResolver
from geoloc.io import write_jsonl
from geoloc.kg import GazetteerKG
from geoloc.retrieval.pure import PureRetriever

ROOT = Path(__file__).resolve().parents[1]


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
    # "0 1" reads as one phone-like number, so the query has no house number: the street itself, general route
    street_only = _at(hr, "Илинденска 0 1")
    assert street_only.route == "general" and 42.0 <= street_only.lat <= 42.0075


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
        assert not isinstance(res, Exception), (q[:20], res)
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


# ---------------------------------------------------------------------------------------------
# P5 review fixes
# ---------------------------------------------------------------------------------------------
PREP_POIS = [
    ("node/901", "Кај Џино", "Центар", 42.011, 21.401),
    ("node/902", "Жичница до Милениумски крст - Водно", "Карпош", 41.975, 21.395),
    ("node/903", "Kaj Tetka Lile", "Аеродром", 41.98, 21.47),
    ("node/904", "Кај чичо 2", "Карпош", 42.012, 21.372),
    ("node/905", "Холидеј Ин до Меѓународен аеродром Скопје", "Центар", 41.99, 21.435),
]


@pytest.fixture(scope="module")
def prep_hr(synth) -> HybridResolver:
    from tests.conftest import make_rec

    pois = [
        make_rec(
            i, kind="poi", name=n, muni=m, lat=la, lon=lo, street="Илинденска" if i == "node/901" else None
        )
        for i, n, m, la, lo in PREP_POIS
    ]
    return HybridResolver.build([*synth, *pois])


@pytest.mark.parametrize("with_muni", [False, True])
def test_poi_names_containing_a_preposition_are_not_landmark_queries(prep_hr, with_muni) -> None:
    for oid, name, muni, *_ in PREP_POIS:
        q = f"{name}, {muni}" if with_muni else name
        r = prep_hr.resolve_all([q])[0]
        assert not isinstance(r, Exception)
        assert (r.route, r.osm_id) == ("general", oid), (q, r)


def test_a_real_landmark_query_still_uses_the_landmark_route_when_the_street_is_named(prep_hr) -> None:
    assert prep_hr.resolve_all(["Партизанска, до Рамстор"])[0].route == "landmark"  # no бб, a street part
    assert prep_hr.resolve_all(["ул. Партизанска бб, кај Рамстор"])[0].osm_id == "node/502"
    # a landmark named like the street part does not turn the whole query into a POI name when бб is given
    assert prep_hr.resolve_all(["Партизанска бб, до Аптека Зегин"])[0].route == "landmark"


# GEOLOC_STRICT_DATA=1: the test FAILS (instead of skipping) when the built gazetteer is missing
STRICT = os.environ.get("GEOLOC_STRICT_DATA") == "1"


@pytest.mark.skipif(
    not (ROOT / "data" / "processed" / "gazetteer.jsonl").is_file() and not STRICT,
    reason="no built gazetteer",
)
def test_real_gazetteer_preposition_pois_are_no_worse_than_pure() -> None:
    """The 20 gazetteer POIs whose names contain a landmark preposition: as written, with the municipality,
    and in the variants real people type (category word, Latin, one typo, "name, street")."""
    from scripts.p5_probes import evaluate_probes

    records = predict.load_gazetteer(ROOT / "data" / "processed" / "gazetteer.jsonl")
    hr = HybridResolver.build(records)
    res = evaluate_probes(records, hr, hr.pr, 120, 20261216)
    assert res["preposition"]["n"] == 40
    assert res["preposition"]["worse"] == []
    assert res["preposition"]["hybrid"] >= res["preposition"]["pure"]
    assert res["unnumbered"]["hybrid"] >= res["unnumbered"]["pure"]
    variants = res["variants"]
    assert {"cat_prefix", "cat_suffix", "typo", "with_street", "latin_plain"} <= set(variants)
    for group, d in variants.items():
        assert d["hybrid"] >= d["pure"] - 0.06, (group, d)
        if group != "typo":
            assert d["worse"] == [], (group, d["worse"])
    # a typo can make the POI tie exactly with 160 records of a same-named street; pure then wins by row order
    assert sum(len(d["worse"]) for d in variants.values()) <= 1


def test_category_word_typo_and_street_variants_of_a_preposition_poi(prep_hr) -> None:
    for text, oid in [
        ("ресторан Кај Џино", "node/901"),
        ("Кај Џино ресторан, Центар", "node/901"),
        ("Жичница до Милениумски крст - Водно ресторан", "node/902"),
        ("ресторан Жичница до Милениумски крст - Водно", "node/902"),
        ("Жичница до Милениумски њкрст - Водно", "node/902"),  # one typo
        ("zicnica do milenium krst - Vodno", "node/902"),
        ("Кај Џино, Илинденска", "node/901"),  # "name, street" with no number
        ("кафана Kaj Tetka Lile, Аеродром", "node/903"),
    ]:
        r = prep_hr.resolve_all([text])[0]
        assert (r.route, r.osm_id) == ("general", oid), (text, r)


def test_landmark_queries_still_use_the_landmark_route_when_the_landmark_name_has_a_preposition(
    prep_hr,
) -> None:
    # бб / a street-type word make the preposition a landmark phrase even if the landmark's name contains one
    for text in (
        "ул. Партизанска бб, до Кај Џино",
        "Партизанска бб, кај Кај Џино",
        "ул. Партизанска, до Кај Џино",
    ):
        assert prep_hr.resolve_all([text])[0].route == "landmark", text


def test_street_without_numbered_records_gets_its_street_level_point(hr) -> None:
    """The named street has no numbers: not "7 on another street" (Партизанска 7 exists), but this street."""
    street = [r for r in hr.records if r.get("street") == "Безброен"]
    for q in ("ул. Безброен бр. 7", "Безброен 7, Скопје"):
        r = _at(hr, q)
        assert r.route == "address" and r.detail == "street-centroid", (q, r)
        assert min(haversine_m(r.lat, r.lon, x["lat"], x["lon"]) for x in street) < 5
        assert haversine_m(r.lat, r.lon, 42.0235, 21.4235) > 5000  # not Партизанска 7


def test_ir_top1_street_way_record_is_not_returned_as_the_house(hr) -> None:
    """A typo'd street name whose IR top-1 is the street's way record: the number is placed on that street."""
    r = _at(hr, "Илинденск бр. 6")  # no street is named so; the IR top-1 street is Илинденска
    assert (r.route, r.detail) == ("address", "interpolated")
    assert haversine_m(r.lat, r.lon, 42.003, 21.4) < 2
    r2 = _at(hr, "Безброн бр. 7")  # top-1 is the way/20 street record of Безброен (no numbered records)
    assert r2.route == "address" and r2.detail == "street-centroid"
    assert haversine_m(r2.lat, r2.lon, 42.3, 21.7) < 1500


def test_medoid_and_street_order_are_sparql_not_python(synth, monkeypatch) -> None:
    hr = HybridResolver.build(synth)  # fresh: the expected-loss choices are memoised per resolver
    calls = {"choice": 0, "rank": 0}
    real_c, real_r = hr.kg.expected_loss_choice, hr.kg.rank_streets

    def c(*a, **k):
        calls["choice"] += 1
        return real_c(*a, **k)

    def r(*a, **k):
        calls["rank"] += 1
        return real_r(*a, **k)

    monkeypatch.setattr(hr.kg, "expected_loss_choice", c)
    monkeypatch.setattr(hr.kg, "rank_streets", r)
    assert not hasattr(hr, "_medoid")
    hr.resolve_all(["Илинденска", "Партизанска бб, до Рамстор", "Улица 4 9"])
    assert calls["choice"] >= 1 and calls["rank"] >= 1


def test_hybrid_output_is_identical_across_processes_and_hash_seeds(tmp_path: Path, synth) -> None:
    """rdflib iterates terms in hash order: nothing selected by SPARQL may depend on PYTHONHASHSEED."""
    import os
    import subprocess
    import sys

    qs = [
        *QS,
        ("g", "Илинденска"),  # near-tied street records: SPARQL expected-loss choice
        ("h", "Партизанска"),
        ("i", "ул. Партизанска бб, до Рамстор"),
        ("j", "Улица 4 бр. 5, Драчево"),
        ("k", "Безброен бр. 7"),
        ("l", "ОУ Гоце Делчев, Аеродром"),
        ("m", "Асномска 12, Карпош"),
    ]
    inp = _input(tmp_path, synth, qs)
    outs = []
    for seed in ("1", "424242"):
        out = tmp_path / f"o{seed}"
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONUTF8": "1"}
        cmd = [
            sys.executable,
            "-m",
            "geoloc.predict",
            "--input",
            str(inp),
            "--output",
            str(out),
            "--mode",
            "hybrid",
        ]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, cwd=ROOT)
        assert proc.returncode == 0, proc.stderr[-600:]
        outs.append((out / "predictions.jsonl").read_bytes())
    assert outs[0] == outs[1] and outs[0].count(b"\n") == len(qs)


# ---------------------------------------------------------------------------------------------
# "ул. N" is "Улица N" (a street named by its number), not a street literally called "N"
# ---------------------------------------------------------------------------------------------
def _ul_gazetteer():
    from tests.conftest import make_rec

    return [
        make_rec(
            "n/1", street="Улица 1", hn="3", lat=41.95, lon=21.55, settlement="Идризово", muni="Гази Баба"
        ),
        make_rec(
            "n/2", street="Улица 1", hn="9", lat=41.951, lon=21.55, settlement="Идризово", muni="Гази Баба"
        ),
        make_rec(
            "n/3", street="Улица 1", hn="17", lat=41.80, lon=21.30, settlement="Бардовци", muni="Карпош"
        ),
        make_rec("n/4", street="1", hn="4", lat=42.2, lon=21.7, settlement="Скопје", muni="Чаир"),
        make_rec("n/5", street="1", hn="5", lat=42.2005, lon=21.7, settlement="Скопје", muni="Чаир"),
    ]


@pytest.mark.parametrize(
    ("text", "oid"),
    [
        ("ул. 1 бр. 9", "n/2"),
        ("ул.1 бр.9, Идризово", "n/2"),
        ("ul. 1 br. 9", "n/2"),
        ("ул. 1 бр. 17 Бардовци", "n/3"),
        ("Улица 1 бр. 3", "n/1"),
    ],
)
def test_ul_digit_street_is_the_village_street_named_by_its_number(text, oid) -> None:
    hr = HybridResolver.build(_ul_gazetteer())
    r = hr.resolve_all([text])[0]
    assert (r.route, r.osm_id) == ("address", oid), (text, r)


def test_ul_digit_street_with_a_missing_number_stays_on_that_street_not_on_a_street_called_1() -> None:
    hr = HybridResolver.build(_ul_gazetteer())
    r = hr.resolve_all(["ул. 1 бр. 6, Идризово"])[0]
    assert r.route == "address" and r.detail == "interpolated"
    assert 41.95 < r.lat < 41.951  # between Улица 1 3 and 9 in Идризово, not on the street "1" at 42.2


def test_ul_digit_is_read_literally_when_no_numbered_street_of_that_name_exists() -> None:
    from tests.conftest import make_rec

    only_literal = [
        make_rec("n/4", street="1", hn="4", lat=42.2),
        make_rec("n/5", street="1", hn="5", lat=42.2005),
    ]
    hr = HybridResolver.build(only_literal)
    r = hr.resolve_all(["ул. 1 бр. 5"])[0]
    assert (r.route, r.osm_id) == ("address", "n/5")


def test_interpolated_and_averaged_points_are_rounded_to_seven_decimals(hr) -> None:
    for q in ("Илинденска 5", "Илинденска 6", "Улица 4 бр. 5, Драчево", "zzzzzzzz qqqqqqqq"):
        r = _at(hr, q)
        assert r.osm_id is None, q
        for v in (r.lat, r.lon):
            assert round(v, 7) == v
    c = hr._fallback("Карпош")
    assert round(c.lat, 7) == c.lat and round(c.lon, 7) == c.lon
