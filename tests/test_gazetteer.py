"""Gazetteer extraction tests: pure helpers (no PBF) and slow integration tests on the real PBF."""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import shapely
from shapely.geometry import box

from geoloc.gazetteer import extract as ex
from geoloc.gazetteer.boundaries import (
    CANONICAL_MUNICIPALITIES,
    CITY_REL,
    MUNICIPALITY_RELS,
    BoundaryError,
    PolygonIndex,
    build_boundaries,
    canonical_municipality_name,
    load_boundaries,
    pick_smallest_id,
)
from geoloc.gazetteer.report import duplicate_keys, housenumber_pattern, render_report
from geoloc.io import GAZETTEER_KEYS, NAME_KEYS, validate_gazetteer_record, write_jsonl

PBF = Path(__file__).resolve().parents[1] / "data" / "macedonia-261212.osm.pbf"


# --------------------------------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------------------------------


def test_unique_node_centroid_counts_repeated_node_once() -> None:
    # A closed square: node 1 appears twice in the way but once in the id->location mapping.
    nodes = {1: (0.0, 0.0), 2: (2.0, 0.0), 3: (2.0, 2.0), 4: (0.0, 2.0)}
    assert ex.unique_node_centroid(nodes) == (1.0, 1.0)


def test_unique_node_centroid_is_order_independent_and_empty_is_none() -> None:
    a = {1: (21.1, 41.1), 2: (21.2, 41.3), 3: (21.4, 41.2)}
    b = dict(reversed(list(a.items())))
    assert ex.unique_node_centroid(a) == ex.unique_node_centroid(b)
    assert ex.unique_node_centroid({}) is None


def test_vote_most_common_then_smallest() -> None:
    assert ex.vote(["б", "а", "б"]) == "б"
    assert ex.vote(["б", "а"]) == "а"  # tie: lexicographically smallest
    assert ex.vote([None, "", "x"]) == "x"
    assert ex.vote([None, None]) is None


def test_merge_street_tags_votes_per_key() -> None:
    merged = ex.merge_street_tags(
        [
            {"name": "A", "highway": "residential", "old_name": "Стара"},
            {"name": "A", "highway": "residential"},
            {"name": "A", "highway": "service"},
        ]
    )
    assert merged == {"highway": "residential", "name": "A", "old_name": "Стара"}
    assert list(merged) == sorted(merged)


def test_pick_smallest_id() -> None:
    assert pick_smallest_id([30, 7, 12]) == 7
    assert pick_smallest_id([]) is None


def test_polygon_index_tie_rule_on_shared_border() -> None:
    # Two squares share the edge x = 1. Relation ids deliberately in the "wrong" insertion order.
    idx = PolygonIndex({50: box(1, 0, 2, 1), 9: box(0, 0, 1, 1)})
    assert idx.covering_ids(1.0, 0.5) == [9, 50]
    assert idx.locate(1.0, 0.5) == 9  # border point: smallest relation id wins
    assert idx.locate(0.5, 0.5) == 9
    assert idx.locate(1.5, 0.5) == 50
    assert idx.locate(3.0, 3.0) is None


def test_canonical_municipality_names() -> None:
    assert canonical_municipality_name("Општина Аеродром") == "Аеродром"
    assert len(MUNICIPALITY_RELS) == 10
    assert CITY_REL == 2439740 and CITY_REL not in MUNICIPALITY_RELS
    assert set(CANONICAL_MUNICIPALITIES) == set(MUNICIPALITY_RELS.values())


def _tags_for(rid: int) -> dict[str, str]:
    return {"name": "Општина " + MUNICIPALITY_RELS[rid]}


def test_build_boundaries_rejects_unexpected_settlement_count() -> None:
    muns = {rid: box(0, 0, 1, 1) for rid in MUNICIPALITY_RELS}
    with pytest.raises(BoundaryError, match="54"):
        build_boundaries(
            box(0, 0, 1, 1), {r: _tags_for(r) for r in muns}, muns, {1: ({"name": "X"}, box(0, 0, 1, 1))}
        )


def test_build_boundaries_rejects_name_mismatch() -> None:
    muns = {rid: box(0, 0, 1, 1) for rid in MUNICIPALITY_RELS}
    tags = {r: _tags_for(r) for r in muns}
    tags[2433521] = {"name": "Општина Центар Жупа"}
    with pytest.raises(BoundaryError, match="expected name"):
        build_boundaries(box(0, 0, 1, 1), tags, muns, {})


def test_classify_precedence() -> None:
    both = {"name": "Аптека", "amenity": "pharmacy", "addr:street": "С", "addr:housenumber": "1"}
    assert ex.classify("way", both) == "poi"
    assert (
        ex.classify(
            "way", {"addr:street": "С", "addr:housenumber": "1", "highway": "residential", "name": "С"}
        )
        == "address"
    )
    assert ex.classify("way", {"highway": "residential", "name": "С"}) == "street"
    assert ex.classify("node", {"highway": "residential", "name": "С"}) is None  # nodes never become streets
    assert ex.classify("way", {"highway": "platform", "name": "С"}) is None
    assert ex.classify("way", {"highway": "residential"}) is None  # unnamed
    assert ex.classify("node", {"place": "suburb", "name": "Г"}) == "place"
    assert ex.classify("node", {"addr:housenumber": "5"}) is None
    assert ex.drop_reason("node", {"addr:housenumber": "5"}) == "housenumber_without_street"
    assert ex.drop_reason("node", {"addr:street": "С"}) == "street_without_housenumber"
    assert ex.drop_reason("node", {"highway": "bus_stop", "name": "С"}) == "named_highway_node"


def test_build_record_address_folds_derived_fields_only() -> None:
    tags = {
        "addr:street": "Cкoпска",
        "addr:housenumber": " 15а ",
        "addr:postcode": "1000",
        "addr:city": "Cкoпje",
    }
    rec = ex.build_record(
        osm_id="way/1",
        kind="address",
        tags=tags,
        lon=21.4300004,
        lat=42.0,
        municipality="Карпош",
        settlement="Cкoпje",
    )
    assert list(rec)[: len(GAZETTEER_KEYS)] == list(GAZETTEER_KEYS)
    assert list(rec["names"]) == list(NAME_KEYS)
    assert rec["street"] == "Скопска"  # folded
    assert rec["settlement"] == "Скопје"  # folded
    assert rec["housenumber"] == "15а" and isinstance(rec["housenumber"], str)  # stripped string
    assert rec["names"]["name"] == "Скопска 15а"  # "{street} {housenumber}" default
    assert rec["tags"]["addr:street"] == tags["addr:street"]  # raw preserved
    assert rec["lon"] == 21.43 and rec["postcode"] == "1000"
    assert "members" not in rec
    assert validate_gazetteer_record(rec) == []


def test_build_record_poi_keeps_name_sq_unfolded_and_optional_address() -> None:
    tags = {"name": "Cкoпje", "name:sq": "Shkup", "amenity": "cafe", "addr:housenumber": "бб"}
    rec = ex.build_record(
        osm_id="node/2", kind="poi", tags=tags, lon=21.4, lat=42.0, municipality="Центар", settlement="Скопје"
    )
    assert rec["names"]["name"] == "Скопје" and rec["names"]["name:sq"] == "Shkup"
    assert rec["street"] is None and rec["housenumber"] == "бб"  # nothing invented
    assert rec["postcode"] is None


def test_merge_street_group() -> None:
    def piece(i: int, nodes: dict[int, tuple[float, float]], **extra: str) -> ex.StreetPiece:
        tags = {"highway": "residential", "name": "Партизанска", **extra}
        return ex.StreetPiece("way", i, tags, nodes, "Карпош", "Скопје")

    # Node 2 is shared by both ways and must be counted once.
    p1 = piece(9, {1: (0.0, 0.0), 2: (2.0, 0.0)}, old_name="Стара")
    p2 = piece(4, {2: (2.0, 0.0), 3: (4.0, 6.0)})
    rec = ex.merge_street_group([p1, p2])
    assert rec["osm_id"] == "way/4"  # smallest way id
    assert rec["members"] == ["way/4", "way/9"]
    assert (rec["lon"], rec["lat"]) == (2.0, 2.0)  # mean of 3 unique nodes
    assert rec["names"]["old_name"] == "Стара"  # non-null vote
    assert rec["street"] == "Партизанска" and rec["housenumber"] is None and rec["kind"] == "street"
    assert validate_gazetteer_record(rec) == []


def test_merge_street_group_relation_only_uses_relation_id() -> None:
    p = ex.StreetPiece(
        "relation", 77, {"highway": "pedestrian", "name": "Плоштад"}, {1: (1.0, 1.0)}, "Центар", "Скопје"
    )
    assert ex.merge_street_group([p])["osm_id"] == "relation/77"


def test_relation_nodes_multipolygon_uses_outer_ways_only() -> None:
    ways = {10: {1: (0.0, 0.0), 2: (1.0, 0.0)}, 11: {3: (5.0, 5.0)}, 12: {4: (9.0, 9.0)}}
    members = [("w", 10, "outer"), ("w", 11, "inner"), ("w", 12, ""), ("n", 99, "label")]
    locs = {99: (7.0, 7.0)}
    mp = ex.relation_nodes({"type": "multipolygon"}, members, ways, locs)
    assert sorted(mp) == [1, 2, 4]
    other = ex.relation_nodes({"type": "site"}, members, ways, locs)
    assert sorted(other) == [1, 2, 3, 4, 99]


def test_osm_sort_key_orders_type_then_numeric_id() -> None:
    ids = ["relation/2", "way/10", "node/100", "way/9", "node/20"]
    assert sorted(ids, key=ex.osm_sort_key) == ["node/20", "node/100", "way/9", "way/10", "relation/2"]


def test_housenumber_pattern_and_duplicates() -> None:
    assert housenumber_pattern("15а") == "9C"
    assert housenumber_pattern("12/3b") == "9/9L"
    base = {"kind": "address", "street": "Ул", "settlement": "С", "municipality": "М"}
    recs = [
        {**base, "osm_id": "way/1", "housenumber": "5А", "lat": 42.0, "lon": 21.4},
        {**base, "osm_id": "way/2", "housenumber": "5а", "lat": 42.0, "lon": 21.4001},
        {**base, "osm_id": "way/3", "housenumber": "7", "lat": 42.0, "lon": 21.4},
        {**base, "osm_id": "way/4", "housenumber": "7", "lat": 42.01, "lon": 21.4},
    ]
    dups = duplicate_keys(recs)
    assert [(k, len(g)) for k, g, _ in dups] == [(("Ул", "5а"), 2), (("Ул", "7"), 2)]
    assert dups[0][2] < 20 and dups[1][2] > 1000


def test_render_report_smoke_has_license_hash_and_no_timestamp() -> None:
    rec = ex.build_record(
        osm_id="way/1",
        kind="address",
        tags={"addr:street": "Ул", "addr:housenumber": "1"},
        lon=21.4,
        lat=42.0,
        municipality="Карпош",
        settlement="Скопје",
    )
    text = render_report([rec], ex.BuildStats(), "ab" * 32)
    assert "ab" * 32 in text and "OpenStreetMap contributors" in text and "ODbL 1.0" in text
    assert "## 9. Comparison" in text


def test_cli_refuses_wrong_sha_and_existing_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import build_gazetteer as cli

    fake = tmp_path / "fake.osm.pbf"
    fake.write_bytes(b"not a pbf")
    out, rep = tmp_path / "g.jsonl", tmp_path / "r.md"
    argv = ["--pbf", str(fake), "--out", str(out), "--report", str(rep)]
    assert cli.main(argv) == 2  # SHA mismatch
    assert not out.exists()

    monkeypatch.setattr(cli, "PBF_SHA256", hashlib.sha256(b"not a pbf").hexdigest())
    rec = ex.build_record(
        osm_id="way/1",
        kind="address",
        tags={"addr:street": "Ул", "addr:housenumber": "1"},
        lon=21.4,
        lat=42.0,
        municipality="Карпош",
        settlement="Скопје",
    )
    monkeypatch.setattr(cli, "build_gazetteer_with_stats", lambda _p: ([rec], ex.BuildStats()))
    out.write_text("keep me", encoding="utf-8")
    assert cli.main(argv) == 2  # existing output, no --force
    assert out.read_text(encoding="utf-8") == "keep me"
    assert cli.main([*argv, "--force"]) == 0
    assert out.read_bytes().endswith(b"\n") and b"\r" not in out.read_bytes()
    assert fake.read_bytes() == b"not a pbf"  # input untouched


# --------------------------------------------------------------------------------------------------
# Integration tests on the real PBF
# --------------------------------------------------------------------------------------------------

TARGETS = {"address": 8199, "poi": 3867, "street": 1729, "place": 273}


@pytest.fixture(scope="module")
def built() -> tuple[list[dict[str, Any]], ex.BuildStats]:
    return ex.build_gazetteer_with_stats(PBF)


@pytest.fixture(scope="module")
def records(built: tuple[list[dict[str, Any]], ex.BuildStats]) -> list[dict[str, Any]]:
    return built[0]


@pytest.mark.slow
def test_every_record_valid(records: list[dict[str, Any]]) -> None:
    bad = [(r["osm_id"], p) for r in records if (p := validate_gazetteer_record(r))]
    assert not bad, bad[:5]


@pytest.mark.slow
def test_osm_id_unique_and_sorted(records: list[dict[str, Any]]) -> None:
    ids = [r["osm_id"] for r in records]
    assert len(ids) == len(set(ids))
    assert ids == sorted(ids, key=ex.osm_sort_key)


@pytest.mark.slow
def test_municipality_and_settlement_complete(records: list[dict[str, Any]]) -> None:
    assert all(r["municipality"] in CANONICAL_MUNICIPALITIES for r in records)
    assert all(isinstance(r["settlement"], str) and r["settlement"].strip() for r in records)


@pytest.mark.slow
def test_all_points_inside_city_polygon(records: list[dict[str, Any]]) -> None:
    city = load_boundaries(PBF).city
    prepared = shapely.prepared.prep(city)
    outside = [r["osm_id"] for r in records if not prepared.covers(shapely.Point(r["lon"], r["lat"]))]
    assert not outside, outside[:10]


@pytest.mark.slow
def test_housenumbers_are_strings(records: list[dict[str, Any]]) -> None:
    for r in records:
        assert r["housenumber"] is None or (
            isinstance(r["housenumber"], str) and r["housenumber"] == r["housenumber"].strip()
        )
    assert all(r["housenumber"] for r in records if r["kind"] == "address")
    assert all(r["street"] for r in records if r["kind"] == "address")


@pytest.mark.slow
def test_counts_within_two_percent_of_design(records: list[dict[str, Any]]) -> None:
    counts = Counter(r["kind"] for r in records)
    for kind, target in TARGETS.items():
        assert abs(counts[kind] - target) <= 0.02 * target, (kind, counts[kind], target)


@pytest.mark.slow
def test_old_name_and_name_sq_street_counts(records: list[dict[str, Any]]) -> None:
    streets = [r for r in records if r["kind"] == "street"]
    assert len({r["street"] for r in streets if r["names"]["old_name"]}) == 40
    assert len({r["street"] for r in streets if r["names"]["name:sq"]}) == 23


@pytest.mark.slow
def test_no_homoglyph_left_in_derived_fields(records: list[dict[str, Any]]) -> None:
    from geoloc.normalize import fold_homoglyphs

    for r in records:
        for value in (r["street"], r["settlement"], r["names"]["name"]):
            assert fold_homoglyphs(value) == value, (r["osm_id"], value)


@pytest.mark.slow
def test_street_records_carry_members_and_others_do_not(records: list[dict[str, Any]]) -> None:
    for r in records:
        if r["kind"] == "street":
            assert r["osm_id"] in r["members"]
            assert r["members"] == sorted(r["members"], key=ex.osm_sort_key)
        else:
            assert "members" not in r


@pytest.mark.slow
def test_build_is_deterministic(
    records: list[dict[str, Any]], tmp_path_factory: pytest.TempPathFactory
) -> None:
    d = tmp_path_factory.mktemp("determinism")
    second = ex.build_gazetteer(PBF)
    write_jsonl(d / "a.jsonl", records)
    write_jsonl(d / "b.jsonl", second)
    ha = hashlib.sha256((d / "a.jsonl").read_bytes()).hexdigest()
    hb = hashlib.sha256((d / "b.jsonl").read_bytes()).hexdigest()
    assert ha == hb


@pytest.mark.slow
def test_street_key_unique(records: list[dict[str, Any]]) -> None:
    """One street record per (folded name, municipality, settlement): homoglyph variants must merge."""
    keys = Counter(
        (r["street"], r["municipality"], r["settlement"]) for r in records if r["kind"] == "street"
    )
    dupes = {k: n for k, n in keys.items() if n > 1}
    assert not dupes, dupes


@pytest.mark.slow
def test_street_points_mostly_inside_own_municipality(
    built: tuple[list[dict[str, Any]], ex.BuildStats],
) -> None:
    records, stats = built
    n_streets = sum(1 for r in records if r["kind"] == "street")
    # Reviewer measured 8 of 1,729; guard against a regression in merging/assignment.
    assert len(stats.street_point_other_municipality) <= 0.01 * n_streets
    assert len(stats.street_point_other_settlement) <= 0.01 * n_streets
