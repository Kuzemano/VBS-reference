"""The gazetteer knowledge graph (rdflib + SPARQL): build, load, queries, distance function, fall-backs."""

from __future__ import annotations

from pathlib import Path

import pytest
import rdflib
from rdflib import Graph, Literal
from tests.conftest import make_rec  # noqa: F401  (fixture module)

from geoloc.kg import GEOF, GZ, GazetteerKG, build_graph, geof_distance, street_key


@pytest.fixture(scope="module")
def kg(synth) -> GazetteerKG:
    return GazetteerKG.build(synth)


def _row(kg: GazetteerKG, osm_id: str) -> int:
    return next(i for i, r in enumerate(kg.records) if r["osm_id"] == osm_id)


def test_graph_triples_and_vocabulary(synth) -> None:
    g = build_graph(synth)
    n = {
        c: len(set(g.subjects(rdflib.RDF.type, c)))
        for c in (GZ.Address, GZ.POI, GZ.StreetSegment, GZ.Place, GZ.Municipality, GZ.Settlement, GZ.Street)
    }
    assert n[GZ.Address] == sum(1 for r in synth if r["kind"] == "address")
    assert n[GZ.POI] == 6 and n[GZ.StreetSegment] == 5 and n[GZ.Place] == 2
    assert n[GZ.Municipality] == 5 and n[GZ.Settlement] == 3
    # streets: Илинденска, Асномска, Нова, Партизанска, Улица 4 (one entity per name + municipality +
    # settlement)
    assert n[GZ.Street] == 6
    assert len(list(g.triples((None, GZ.onStreet, None)))) == sum(
        1 for r in synth if r["kind"] != "street" and r["kind"] != "place" and street_key(r)
    )
    assert len(list(g.triples((None, GZ.segmentOf, None)))) == 5
    assert len(list(g.triples((None, GZ.inMunicipality, None)))) >= len(synth)


def test_house_number_literals(synth) -> None:
    g = build_graph(synth)
    u = next(g.subjects(GZ.osmId, Literal("node/150")))
    assert str(g.value(u, GZ.hasHouseNumber)) == "8а"
    assert g.value(u, GZ.houseNum) == Literal(8, datatype=rdflib.XSD.integer)
    assert str(g.value(u, GZ.houseSuffix)) == "a"
    assert g.value(u, GZ.houseParity) == Literal(0, datatype=rdflib.XSD.integer)


def test_on_street_links_go_through_normalised_name_settlement_and_gap(kg: GazetteerKG, synth) -> None:
    a, b = _row(kg, "node/108"), _row(kg, "node/203")
    assert kg.street_of[a] == kg.street_of[b] >= 0
    assert kg.streets[kg.street_of[a]].key == "ilindenska"
    # the street way record joins the same entity; Асномска (other municipality) is another one
    assert kg.segment_of[_row(kg, "way/1")] == kg.street_of[a]
    assert kg.street_of[_row(kg, "node/301")] != kg.street_of[a]
    assert kg.muni_of_row[_row(kg, "node/301")] == "Карпош"
    assert kg.settle_of_row[_row(kg, "node/601")] == "Драчево"


def test_street_aliases_are_searchable_by_name_set(kg: GazetteerKG) -> None:
    nova = kg.streets_by_name[frozenset({"nova"})]
    assert (
        nova and kg.streets_by_name[frozenset({"stara"})] == nova
    )  # old_name: "Стара улица" (улица is dropped)
    assert kg.streets_by_name[frozenset({"ilindenska"})]


def test_schema_fields_only_no_tags(synth) -> None:
    noisy = [{**r, "tags": {"x": "secret-tag-value"}, "members": ["way/9"]} for r in synth]
    g = build_graph(noisy)
    assert not any("secret-tag-value" in str(o) or "way/9" in str(o) for _, _, o in g)


def test_number_queries(kg: GazetteerKG) -> None:
    j = kg.street_of[_row(kg, "node/108")]
    assert [r.num for r in kg.objects_with_number(j, 8, "")] == [8]
    assert [(r.num, r.suffix) for r in kg.objects_with_number(j, 8)] == [(8, ""), (8, "a")]
    assert kg.objects_with_number(j, 6) == []
    lo, hi = kg.neighbour(j, 6, lower=True), kg.neighbour(j, 6, lower=False)
    assert (lo.num, hi.num) == (4, 8)  # same parity first: odd 3 / 9 are not preferred
    lo5, hi5 = kg.neighbour(j, 5, lower=True), kg.neighbour(j, 5, lower=False)
    assert (lo5.num, hi5.num) == (3, 9)
    assert kg.neighbour(j, 99, lower=False) is None
    assert kg.neighbour(j, 0, lower=True) is None
    # the other street is never touched
    assert [r.row for r in kg.objects_with_number(j, 6)] == []


def test_parity_falls_back_to_the_other_parity_on_a_side_without_it(kg: GazetteerKG) -> None:
    j = kg.street_of[_row(kg, "node/601")]  # Улица 4: numbers 3 and 9 only (odd)
    assert kg.neighbour(j, 4, lower=True).num == 3
    assert kg.neighbour(j, 4, lower=False).num == 9


def test_geof_distance_function_in_sparql(kg: GazetteerKG) -> None:
    from rdflib.plugins.sparql import prepareQuery

    q = prepareQuery(
        f"PREFIX geo: <http://www.opengis.net/ont/geosparql#> PREFIX geof: <{GEOF}> PREFIX gz: <{GZ}>"
        " SELECT (geof:distance(?a, ?b) AS ?d) WHERE {"
        " ?x geo:hasGeometry/geo:asWKT ?a . ?y geo:hasGeometry/geo:asWKT ?b }"
    )
    ux, uy = kg.row_uri[_row(kg, "node/501")], kg.row_uri[_row(kg, "node/502")]
    d = float(next(iter(kg.graph.query(q, initBindings={"x": ux, "y": uy})))[0])
    assert d == pytest.approx(69.3, abs=1.0)  # 0.0005 deg lat = 55.6 m, 0.0005 deg lon = 41.3 m


def test_geof_distance_python_function() -> None:
    a = Literal("POINT(21.4 42.0)")
    b = Literal("POINT(21.4 42.001)")
    assert float(geof_distance(a, b)) == pytest.approx(111.2, abs=0.5)
    assert float(geof_distance(a, Literal("garbage"))) == float("inf")
    assert float(geof_distance(a, b, Literal("metre"))) == pytest.approx(111.2, abs=0.5)


def test_near_on_street_uses_the_distance_filter(kg: GazetteerKG) -> None:
    street = kg.street_of[_row(kg, "node/502")]
    near = kg.near_on_street(street, _row(kg, "node/501"), 150)
    assert [r.row for r in near] == [_row(kg, "node/502")]  # the landmark itself and far records excluded
    wide = kg.near_on_street(street, _row(kg, "node/501"), 5000)
    assert len(wide) == 4 and wide[0].row == _row(kg, "node/502")  # nearest first (incl. the way record)


def test_same_name_count_and_aggregates(kg: GazetteerKG) -> None:
    assert kg.same_name_in_settlement(_row(kg, "node/501")) == 1
    c = kg.municipality_centroid("Карпош")
    assert c == pytest.approx(
        (42.1005, 21.5), abs=1e-3
    )  # mean of the Карпош address 6, 12 (the way is not counted)
    city = kg.municipality_centroid(None)
    assert city is not None and 41.9 < city[0] < 42.2
    assert kg.municipality_centroid("Непостоечка") is None
    near = kg.street_nearest_to_centroid(kg.street_of[_row(kg, "node/601")])
    assert near is not None and near.row in (_row(kg, "node/601"), _row(kg, "node/602"))


def test_ttl_round_trip_is_loaded(tmp_path: Path, synth) -> None:
    ttl = tmp_path / "gazetteer.ttl"
    build_graph(synth).serialize(ttl, format="turtle")
    kg = GazetteerKG.build(synth, ttl)
    assert kg.source == "ttl" and "loaded" in kg.note
    j = kg.street_of[_row(kg, "node/108")]
    assert [r.num for r in kg.objects_with_number(j, 8, "")] == [8]


def test_missing_ttl_builds_from_jsonl(tmp_path: Path, synth) -> None:
    kg = GazetteerKG.build(synth, tmp_path / "nope.ttl")
    assert kg.source == "jsonl" and "not found" in kg.note


def test_garbage_ttl_falls_back_to_jsonl(tmp_path: Path, synth, caplog) -> None:
    bad = tmp_path / "gazetteer.ttl"
    bad.write_text("this is @@@ not turtle {{{", encoding="utf-8")
    with caplog.at_level("WARNING"):
        kg = GazetteerKG.build(synth, bad)
    # the cheap prefix scan rejects it before any parse: it never declares our namespace
    assert kg.source == "jsonl" and "skipped before parsing" in kg.note
    assert any("building the graph from gazetteer.jsonl" in m for m in caplog.messages)


def test_broken_ttl_that_claims_our_namespace_is_reported_as_unparsable(tmp_path: Path, synth) -> None:
    bad = tmp_path / "gazetteer.ttl"
    bad.write_text(f"@prefix gz: <{GZ}> .\ngz:a gz:b @@@ {{{{ broken", encoding="utf-8")
    kg = GazetteerKG.build(synth, bad)
    assert kg.source == "jsonl" and "could not be used" in kg.note


def test_foreign_vocabulary_ttl_is_not_guessed(tmp_path: Path, synth) -> None:
    other = tmp_path / "gazetteer.ttl"
    other.write_text(
        "@prefix ex: <http://example.org/> .\n@prefix geo: <http://www.opengis.net/ont/geosparql#> .\n"
        'ex:a a ex:Thing ; ex:label "x" ;\n'
        '  geo:hasGeometry [ geo:asWKT "POINT(21.4 42.0)"^^geo:wktLiteral ] .\n',
        encoding="utf-8",
    )
    kg = GazetteerKG.build(synth, other)
    assert kg.source == "jsonl" and "skipped before parsing" in kg.note


def test_ttl_that_declares_our_namespace_but_describes_nothing_is_not_usable(tmp_path: Path, synth) -> None:
    thin = tmp_path / "gazetteer.ttl"
    thin.write_text(f'@prefix gz: <{GZ}> .\ngz:x gz:name "only one record" .\n', encoding="utf-8")
    kg = GazetteerKG.build(synth, thin)
    assert kg.source == "jsonl" and "not usable" in kg.note


def test_oversized_ttl_is_not_parsed(tmp_path: Path, synth, monkeypatch) -> None:
    ttl = tmp_path / "gazetteer.ttl"
    build_graph(synth).serialize(ttl, format="turtle")
    monkeypatch.setattr("geoloc.kg.MAX_TTL_BYTES", 1024)
    kg = GazetteerKG.build(synth, ttl)
    assert kg.source == "jsonl" and "over the 0 MB limit" in kg.note


def test_street_spanning_two_municipalities_is_one_entity() -> None:
    """A boulevard crosses a municipality border: its numbers interpolate across the border."""
    recs = [
        make_rec("n/1", street="Огромен", hn="2", muni="Центар", lat=42.000),
        make_rec("n/2", street="Огромен", hn="4", muni="Центар", lat=42.002),
        make_rec("n/3", street="Огромен", hn="6", muni="Карпош", lat=42.004),
        make_rec("n/4", street="Огромен", hn="8", muni="Карпош", lat=42.006),
    ]
    kg = GazetteerKG.build(recs)
    assert len({kg.street_of[i] for i in range(4)}) == 1
    st = kg.streets[kg.street_of[0]]
    assert st.municipalities == ("Карпош", "Центар") and st.settlement == "Скопје"
    j = kg.street_of[0]
    lo, hi = kg.neighbour(j, 5, lower=True), kg.neighbour(j, 5, lower=False)
    assert (lo.num, hi.num) == (4, 6)  # no odd number exists: the other parity is used, across the border
    assert (kg.muni_of_row[lo.row], kg.muni_of_row[hi.row]) == ("Центар", "Карпош")


def test_same_name_stretches_more_than_the_gap_apart_are_two_streets() -> None:
    recs = [
        make_rec("n/1", street="Двојна", hn="1", lat=42.000),
        make_rec("n/2", street="Двојна", hn="3", lat=42.004),  # 445 m from n/1: the same street
        make_rec("n/3", street="Двојна", hn="1", lat=42.040),  # 4.4 km away: another street of that name
        make_rec("n/4", street="Двојна", hn="3", lat=42.043),
    ]
    kg = GazetteerKG.build(recs)
    assert kg.street_of[0] == kg.street_of[1] != kg.street_of[2] == kg.street_of[3]
    assert len(kg.streets_by_name[frozenset({"dvojna"})]) == 2
    # a different gap merges them
    import geoloc.kg as kgm

    old = kgm.STREET_GAP_M
    try:
        kgm.STREET_GAP_M = 10_000.0
        merged = GazetteerKG.build(recs)
    finally:
        kgm.STREET_GAP_M = old
    assert len(merged.streets_by_name[frozenset({"dvojna"})]) == 1


def test_expected_loss_choice_is_a_sparql_query_over_ir_weighted_candidates(kg: GazetteerKG) -> None:
    a, b, c = (
        _row(kg, "node/501"),
        _row(kg, "node/502"),
        _row(kg, "node/504"),
    )  # 501/502 are 69 m apart, 504 far
    assert kg.expected_loss_choice([a, b, c]) in (a, b)  # the two close ones support each other
    assert kg.expected_loss_choice([a, b, c], [0.1, 0.1, 5.0]) == c  # a heavy IR weight wins
    assert kg.expected_loss_choice([a]) == a
    assert kg.expected_loss_choice([]) == -1
    n_before = len(kg.graph)
    kg.expected_loss_choice([a, b, c])
    assert len(kg.graph) == n_before  # the transient candidate set is removed again


def test_expected_loss_choice_is_deterministic_on_exact_ties(kg: GazetteerKG) -> None:
    a, b = _row(kg, "node/108"), _row(kg, "node/114")  # equal weights
    first = kg.expected_loss_choice([a, b])
    assert all(kg.expected_loss_choice(r) == first for r in ([a, b], [b, a]))


def test_rank_streets_orders_by_place_match_then_ir_score(kg: GazetteerKG) -> None:
    ilind = kg.street_of[_row(kg, "node/108")]  # Центар
    asnom = kg.street_of[_row(kg, "node/301")]  # Карпош
    assert kg.rank_streets([(ilind, 0.9), (asnom, 0.5)], None, None) == [ilind, asnom]  # IR score alone
    assert kg.rank_streets([(ilind, 0.9), (asnom, 0.5)], "Карпош", None) == [
        asnom,
        ilind,
    ]  # place match first
    assert kg.rank_streets([(ilind, 0.9)], "Карпош", None) == [ilind]
    assert kg.rank_streets([], None, None) == []


def test_empty_or_odd_gazetteer_does_not_crash() -> None:
    kg = GazetteerKG.build([])
    assert kg.stats()["triples"] == 0
    odd = [
        make_rec("n/1", kind="weird", street=None),
        {"osm_id": "n/2", "kind": "address", "lat": 42.0, "lon": 21.4},
    ]
    kg2 = GazetteerKG.build(odd)
    assert len(kg2.records) == 2
    g = Graph()
    assert len(g) == 0


def test_build_is_deterministic(synth) -> None:
    a = sorted(build_graph(synth).serialize(format="nt").splitlines())
    b = sorted(build_graph(synth).serialize(format="nt").splitlines())
    assert a == b


def test_street_aliases_come_from_any_record_named_like_the_street() -> None:
    """A way labelled as a POI (not as a street) that is named like a street carries its aliases to it."""
    recs = [
        make_rec("node/1", street="Илинденска", hn="1", lat=42.0),
        make_rec("node/2", street="Илинденска", hn="3", lat=42.001),
        make_rec("way/9", kind="poi", name="Илинденска", lat=42.0005, **{"old_name": "Партизански пат"}),
        make_rec("way/10", kind="poi", name="Илинденска", lat=42.5, **{"old_name": "Далечен пат"}),
    ]
    kg = GazetteerKG.build(recs)
    assert kg.streets_by_name[frozenset({"partizanski", "pat"})]  # the nearby carrier joins the entity
    assert not kg.streets_by_name.get(frozenset({"dalecen", "pat"}))  # one 55 km away does not
