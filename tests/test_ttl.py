"""gazetteer.ttl: geometry helpers, graph, deterministic writer and the loading invariant for geoloc.kg."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import RDF, XSD, Graph, Literal, URIRef
from shapely import LineString, MultiPolygon, Point, Polygon
from tests.conftest import make_rec  # noqa: F401  (fixture module)

from geoloc.gazetteer import ttl
from geoloc.kg import GEO, GZ, MUNI_NS, REC, GazetteerKG, build_graph
from scripts import build_gazetteer_ttl as cli

SQUARE = [(21.0, 42.0), (21.001, 42.0), (21.001, 42.001), (21.0, 42.001), (21.0, 42.0)]


# ---- geometry helpers -------------------------------------------------------------------------------
def test_closed_building_is_a_polygon_closed_highway_a_line() -> None:
    assert isinstance(ttl.way_geometry({"building": "yes"}, SQUARE), Polygon)
    assert isinstance(ttl.way_geometry({"highway": "residential"}, SQUARE), LineString)
    assert isinstance(ttl.way_geometry({"highway": "pedestrian", "area": "yes"}, SQUARE), Polygon)
    assert isinstance(ttl.way_geometry({"building": "yes", "area": "no"}, SQUARE), LineString)
    assert isinstance(ttl.way_geometry({"junction": "roundabout"}, SQUARE), LineString)
    assert isinstance(ttl.way_geometry({"building": "yes"}, SQUARE[:-1]), LineString)  # open way


def test_degenerate_way_has_no_geometry() -> None:
    assert ttl.way_geometry({}, [(21.0, 42.0)]) is None
    assert ttl.way_geometry({}, [(21.0, 42.0), (21.0, 42.0)]) is None


def test_multipolygon_from_split_ring_with_a_hole() -> None:
    # the outer ring arrives as two open ways, the hole as one closed way
    outer = [[(0.0, 0.0), (4.0, 0.0), (4.0, 4.0)], [(4.0, 4.0), (0.0, 4.0), (0.0, 0.0)]]
    hole = [[(1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0), (1.0, 1.0)]]
    geom = ttl.multipolygon_geometry(outer, hole)
    assert isinstance(geom, Polygon)
    assert geom.area == pytest.approx(16.0 - 1.0)
    assert len(geom.interiors) == 1


def test_multipolygon_without_a_closed_ring_is_none() -> None:
    assert ttl.multipolygon_geometry([[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]], []) is None
    assert ttl.multipolygon_geometry([], []) is None


def test_combine_geometries() -> None:
    a, b = LineString([(0, 0), (1, 1)]), LineString([(2, 2), (3, 3)])
    assert ttl.combine_geometries([a]) is a
    assert ttl.combine_geometries([a, b]).geom_type == "MultiLineString"
    assert ttl.combine_geometries([a, Polygon(SQUARE)]).geom_type == "GeometryCollection"
    assert ttl.combine_geometries([]) is None


def test_wkt_is_lon_lat_trimmed_and_closed() -> None:
    assert ttl.to_wkt(Point(21.4, 42.0)) == "POINT(21.4 42)"
    assert ttl.to_wkt(Point(21.12345678, 42.1)) == "POINT(21.1234568 42.1)"
    assert ttl.to_wkt(LineString([(21.0, 42.0), (21.5, 42.25)])) == "LINESTRING(21 42, 21.5 42.25)"
    wkt = ttl.to_wkt(Polygon(SQUARE))
    assert wkt.startswith("POLYGON((21 42, 21.001 42,") and wkt.endswith("21 42))")
    multi = ttl.to_wkt(MultiPolygon([Polygon(SQUARE)]))
    assert multi.startswith("MULTIPOLYGON(((21 42,")


# ---- the graph --------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def tiny() -> list[dict]:
    muni = make_rec("relation/1", kind="place", name="Центар", lat=42.0, lon=21.43, muni="Центар")
    muni["tags"] = {"boundary": "administrative", "admin_level": "6", "name": "Општина Центар"}
    street = make_rec(
        "way/10",
        kind="street",
        name="Илинденска",
        street="Илинденска",
        lat=42.001,
        lon=21.4,
        **{"old_name": "Стара"},
    )
    street["members"] = ["way/10", "way/11"]
    addr = make_rec("way/20", street="Илинденска", hn="8а", lat=42.0005, lon=21.4001)
    addr["postcode"] = "1000"
    addr["tags"] = {"building": "yes", "addr:street": "Илинденска"}
    poi = make_rec(
        "node/30", kind="poi", name='Аптека "Зегин"', street="Илинденска", lat=42.0007, lon=21.4003
    )
    poi["tags"] = {"amenity": "pharmacy"}
    return [muni, street, addr, poi]


@pytest.fixture(scope="module")
def geoms() -> dict[str, ttl.GeomInfo]:
    return {
        "relation/1": ttl.GeomInfo(MultiPolygon([Polygon(SQUARE)]), "osm-admin-boundary"),
        "way/10": ttl.GeomInfo(
            ttl.combine_geometries(
                [LineString([(21.4, 42.0), (21.4, 42.002)]), LineString([(21.4, 42.002), (21.4, 42.003)])]
            ),
            "osm-street-members",
        ),
        "way/20": ttl.GeomInfo(Polygon(SQUARE), "osm-way"),
        # node/30 deliberately missing: falls back to its representative point
    }


def test_graph_contains_the_kg_graph_and_keeps_the_point_a_point(tiny, geoms) -> None:
    g, stats = ttl.build_full_graph(tiny, geoms)
    assert set(build_graph(tiny)) <= set(g)
    for rec in tiny:
        u = REC[rec["osm_id"].replace("/", "%2F")]
        pts = [str(w) for gnode in g.objects(u, GEO.hasGeometry) for w in g.objects(gnode, GEO.asWKT)]
        assert len(pts) == 1 and pts[0].startswith("POINT(")
    assert stats.fallback_point == ["node/30"]
    assert stats.by_source["osm-way"] == 1


def test_full_geometry_attributes_and_hierarchy(tiny, geoms) -> None:
    g, _ = ttl.build_full_graph(tiny, geoms)
    u = REC["way%2F20"]
    (fg,) = g.objects(u, GZ.fullGeometry)
    assert str(next(g.objects(fg, GEO.asWKT))).startswith("POLYGON((")
    assert (fg, RDF.type, ttl.SF.Polygon) in g
    assert str(next(g.objects(u, GZ.postcode))) == "1000"
    assert str(next(g.objects(u, GZ.category))) == "building=yes"
    assert str(next(g.objects(u, GZ.streetName))) == "Илинденска"
    assert {str(o) for o in g.objects(REC["way%2F10"], GZ.memberOsmId)} == {"way/10", "way/11"}
    assert str(next(g.objects(REC["way%2F10"], GZ.oldName))) == "Стара"
    # municipality -> settlement, municipality record and geometry
    muni = MUNI_NS[ttl.quote("Центар", safe="")]
    assert len(list(g.objects(muni, GZ.hasSettlement))) == 1
    assert (muni, GZ.placeRecord, REC["relation%2F1"]) in g
    assert (muni, GZ.fullGeometry, ttl._geom_uri("relation/1")) in g
    # raw quote characters survive
    assert Literal('Аптека "Зегин"') in set(g.objects(REC["node%2F30"], GZ.name))


def test_odbl_attribution_as_triples(tiny, geoms) -> None:
    g, _ = ttl.build_full_graph(tiny, geoms, jsonl_sha256="ab" * 32)
    d = ttl.DATASET_URI
    assert (d, ttl.DCTERMS.license, ttl.ODBL_URI) in g
    assert str(next(g.objects(d, ttl.DCTERMS.rights))) == "© OpenStreetMap contributors"
    assert (d, GZ.recordCount, Literal(len(tiny), datatype=XSD.integer)) in g
    assert (d, ttl.DCTERMS.issued, Literal("2026-12-16", datatype=XSD.date)) in g


# ---- the writer -------------------------------------------------------------------------------------
def test_round_trip_and_determinism(tiny, geoms, tmp_path: Path) -> None:
    g, _ = ttl.build_full_graph(tiny, geoms)
    a, b = tmp_path / "a.ttl", tmp_path / "b.ttl"
    ttl.serialise(g, a, n_records=len(tiny))
    ttl.serialise(ttl.build_full_graph(tiny, geoms)[0], b, n_records=len(tiny))
    assert a.read_bytes() == b.read_bytes()
    assert ttl.verify_roundtrip(g, a) == ""
    text = a.read_text(encoding="utf-8")
    assert text.startswith("# gazetteer.ttl")
    assert "© OpenStreetMap contributors" in text.split("@prefix")[0]  # ODbL notice in the header comment
    assert "Open Database License (ODbL) 1.0" in text.split("@prefix")[0]
    assert "\r" not in text
    assert str(GZ) in text[: 64 * 1024]  # geoloc.kg's cheap prefix scan


def test_special_characters_round_trip(tmp_path: Path) -> None:
    g = Graph()
    s = URIRef("https://r1.example.org/gazetteer/rec/x")
    for i, text in enumerate(['a "q" b', "line1\nline2", "back\\slash", "tab\tx", "ctrl\x01x", "ќ ѓ џ Ш"]):
        g.add((s, URIRef(f"https://r1.example.org/gazetteer#p{i}"), Literal(text)))
    g.add((s, URIRef("https://r1.example.org/gazetteer#n"), Literal(15, datatype=XSD.integer)))
    path = tmp_path / "x.ttl"
    ttl.serialise(g, path, n_records=0)
    assert ttl.verify_roundtrip(g, path) == ""


# ---- loading invariant for geoloc.kg ----------------------------------------------------------------
def test_kg_loads_the_file_and_answers_like_the_jsonl_build(synth, tmp_path: Path) -> None:
    g, _ = ttl.build_full_graph(synth, {})  # every record falls back to its point: no PBF needed
    path = tmp_path / "gazetteer.ttl"
    ttl.serialise(g, path, n_records=len(synth))
    kg_ttl = GazetteerKG.build(synth, path)
    kg_jsonl = GazetteerKG.build(synth)
    assert kg_ttl.source == "ttl" and kg_jsonl.source == "jsonl"
    assert [s.key for s in kg_ttl.streets] == [s.key for s in kg_jsonl.streets]
    assert [s.members for s in kg_ttl.streets] == [s.members for s in kg_jsonl.streets]
    for j in range(len(kg_ttl.streets)):
        assert kg_ttl.objects_with_number(j, 8) == kg_jsonl.objects_with_number(j, 8)
        assert kg_ttl.street_nearest_to_centroid(j) == kg_jsonl.street_nearest_to_centroid(j)
        assert kg_ttl.neighbour(j, 6, lower=True) == kg_jsonl.neighbour(j, 6, lower=True)
    landmark = next(i for i, r in enumerate(synth) if r["osm_id"] == "node/501")
    for j in range(len(kg_ttl.streets)):
        assert kg_ttl.near_on_street(j, landmark, 500.0) == kg_jsonl.near_on_street(j, landmark, 500.0)


def test_cli_refuses_to_overwrite_and_bad_pbf(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "gazetteer.ttl"
    out.write_text("keep", encoding="utf-8")
    jsonl = tmp_path / "g.jsonl"
    jsonl.write_text("{}\n", encoding="utf-8")
    pbf = tmp_path / "x.osm.pbf"
    pbf.write_bytes(b"not the frozen map")
    assert cli.main(["--pbf", str(pbf), "--gazetteer", str(jsonl), "--out", str(out)]) == 2
    assert "SHA-256 mismatch" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "keep"
    assert (
        cli.main(["--pbf", str(tmp_path / "missing.pbf"), "--gazetteer", str(jsonl), "--out", str(out)]) == 2
    )


def test_cli_never_overwrites_without_force(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not cli.DEFAULT_PBF.is_file():
        pytest.skip("frozen PBF not present")
    out = tmp_path / "gazetteer.ttl"
    out.write_text("keep", encoding="utf-8")
    jsonl = tmp_path / "g.jsonl"
    jsonl.write_text("{}\n", encoding="utf-8")
    assert cli.main(["--gazetteer", str(jsonl), "--out", str(out)]) == 2
    assert "exists" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "keep"
    assert cli.main(["--gazetteer", str(jsonl), "--out", str(cli.DEFAULT_PBF)]) == 2  # never write to the PBF
