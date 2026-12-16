"""``gazetteer.ttl``: the gazetteer as RDF with the full GeoSPARQL geometry (Predlog.md section 3.1).

The file is built from the frozen PBF (geometry) and ``gazetteer.jsonl`` (records), never from anything else.
It extends the graph that :func:`geoloc.kg.build_graph` makes from the jsonl, so our own knowledge-graph
loader reads it back **unchanged** (same vocabulary, same triples) and the predictions do not depend on
whether the file is present. Everything added on top lives on *new* properties that no query of
``geoloc.kg`` touches.

Layout (``gz:`` = https://r1.example.org/gazetteer#, ``geo:`` = GeoSPARQL, ``sf:`` = OGC Simple Features)::

    hierarchy   gz:Municipality gz:hasSettlement gz:Settlement ; street and objects link to their
                municipality / settlement / street as in geoloc.kg (documented there)
    point       object geo:hasGeometry P . P geo:asWKT "POINT(lon lat)"^^geo:wktLiteral  (the jsonl lat/lon)
    geometry    object gz:fullGeometry F . F a geo:Geometry, sf:<Type> ; geo:asWKT "<WKT>" ;
                gz:geometrySource "...". gz:fullGeometry is declared ``rdfs:subPropertyOf geo:hasGeometry``;
                it is a separate property so that ``geo:hasGeometry/geo:asWKT`` (the representative point,
                read by geoloc.kg) stays a POINT.
    attributes  gz:streetName gz:postcode gz:nameSq gz:nameEn gz:oldName gz:altName gz:category ("key=value")
                gz:memberOsmId (the OSM ways/relations merged into one street record)
    dataset     <https://r1.example.org/gazetteer/dataset> dcterms:license/rights/source/provenance

Geometry per record (full precision of the PBF, 7 decimals; GeoSPARQL default CRS = WGS84 lon/lat)::

    node                  POINT
    way                   LINESTRING, or POLYGON when the way is closed and an area (not a highway, ...)
    relation              (MULTI)POLYGON built with shapely from the outer/inner ways of a multipolygon;
                          the 10 municipalities: the assembled boundary polygon;
                          any other relation, or one that cannot be assembled: the representative point
    street record         the merged member ways as one MULTILINESTRING (members listed with gz:memberOsmId)

Not carried over from the jsonl (documented, nothing is lost: ``gazetteer.jsonl`` keeps every original tag):
the raw ``tags`` dict. The tags are about 3/4 of the jsonl bytes (hundreds of ``name:xx`` translations on the
city node) and every triple is paid for in memory at start-up by every solution that loads the graph; only
the address, name and category attributes above are kept as RDF. ``geoloc.kg`` also never reads tags.

Output is deterministic (sorted subjects, predicates and objects, no timestamps); the writer is a small
streaming Turtle emitter so that the bytes do not depend on the rdflib version.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.term import Node
from shapely import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    normalize,
)
from shapely.geometry.base import BaseGeometry
from shapely.ops import polygonize, unary_union

from geoloc.kg import GEO, GZ, MUNI_NS, REC, SETTLE_NS, STREET_NS, build_graph

log = logging.getLogger(__name__)

DCTERMS = Namespace("http://purl.org/dc/terms/")
SF = Namespace("http://www.opengis.net/ont/sf#")
OWL = Namespace("http://www.w3.org/2002/07/owl#")
RGEOM_NS = Namespace(str(REC) + "geom/")  # the POINT node of ``geoloc.kg``
FULLGEOM_NS = Namespace(str(REC) + "fullgeom/")  # the full geometry node (this module)
DATASET_URI = URIRef("https://r1.example.org/gazetteer/dataset")
METADATA_DATASET_URI = URIRef("https://r1.example.org/metadata/gazetteer")
ODBL_URI = URIRef("https://opendatacommons.org/licenses/odbl/1-0/")
GEOFABRIK_URI = URIRef("https://download.geofabrik.de/europe/macedonia.html")
OSM_COPYRIGHT_URI = URIRef("https://www.openstreetmap.org/copyright")
RIGHTS_TEXT = "© OpenStreetMap contributors"
LICENSE_TEXT = "Open Database License (ODbL) 1.0"

# The frozen source (CLAUDE.md): file name, SHA-256, data timestamp from the PBF header.
PBF_NAME = "macedonia-261212.osm.pbf"
PBF_SHA256 = "6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78"
PBF_TIMESTAMP = "2026-12-12T21:21:21Z"  # osmosis_replication_timestamp of the PBF header
ISSUED = "2026-12-16"

CATEGORY_KEYS: tuple[str, ...] = (
    "amenity",
    "shop",
    "office",
    "tourism",
    "healthcare",
    "public_transport",
    "building",
    "highway",
    "place",
    "leisure",
    "historic",
)
LINEAR_KEYS: frozenset[str] = frozenset({"highway", "barrier", "waterway", "railway", "aerialway"})
AREA_RELATION_TYPES: frozenset[str] = frozenset({"multipolygon", "boundary"})
COORD_DECIMALS = 7
_NAME_PROPS = {
    "name:sq": GZ.nameSq,
    "name:en": GZ.nameEn,
    "old_name": GZ.oldName,
    "alt_name": GZ.altName,
}
_SF_CLASS = {
    "Point": SF.Point,
    "LineString": SF.LineString,
    "Polygon": SF.Polygon,
    "MultiPoint": SF.MultiPoint,
    "MultiLineString": SF.MultiLineString,
    "MultiPolygon": SF.MultiPolygon,
    "GeometryCollection": SF.GeometryCollection,
}


# ---------------------------------------------------------------------------------------------------
# Geometry (pure helpers, tested without a PBF)
# ---------------------------------------------------------------------------------------------------
Coords = Sequence[tuple[float, float]]  # (lon, lat)


@dataclass(frozen=True)
class GeomInfo:
    """A geometry and where it came from (``gz:geometrySource``)."""

    geom: BaseGeometry
    source: str


def is_area_way(tags: Mapping[str, str]) -> bool:
    """OSM area semantics of a *closed* way: ``area=yes`` always, ``area=no`` never, otherwise an area unless
    the way carries a linear feature key (highway, barrier, waterway, railway, aerialway) or is a
    roundabout."""
    area = tags.get("area", "").strip().lower()
    if area == "yes":
        return True
    if area == "no":
        return False
    if tags.get("junction") in ("roundabout", "circular"):
        return False
    return not any(k in tags for k in LINEAR_KEYS)


def way_geometry(tags: Mapping[str, str], coords: Coords) -> BaseGeometry | None:
    """LINESTRING, or POLYGON for a closed area way; ``None`` when fewer than two distinct points exist."""
    pts = [(float(x), float(y)) for x, y in coords]
    if len(set(pts)) < 2:
        return None
    if len(pts) >= 4 and pts[0] == pts[-1] and is_area_way(tags):
        return Polygon(pts)
    return LineString(pts)


def multipolygon_geometry(outer: Iterable[Coords], inner: Iterable[Coords]) -> BaseGeometry | None:
    """(MULTI)POLYGON of a multipolygon relation: faces of the outer ways minus faces of the inner ones.

    The member ways may be open (a ring split over several ways): the lines are noded and polygonized.
    Returns ``None`` when no closed ring can be formed.
    """

    def faces(rings: Iterable[Coords]) -> list[Polygon]:
        lines = [LineString(list(c)) for c in rings if len(c) >= 2]
        return list(polygonize(unary_union(lines))) if lines else []

    outer_faces = faces(outer)
    if not outer_faces:
        return None
    shape = unary_union(outer_faces)
    inner_faces = faces(inner)
    if inner_faces:
        shape = shape.difference(unary_union(inner_faces))
    if shape.is_empty or not isinstance(shape, Polygon | MultiPolygon):
        return None
    return normalize(shape)


def combine_geometries(geoms: Sequence[BaseGeometry]) -> BaseGeometry | None:
    """One geometry for several parts: parts of one kind become the matching multi-geometry (a single part
    stays itself), a mix becomes a GEOMETRYCOLLECTION. Order of ``geoms`` is kept."""
    parts: list[BaseGeometry] = []
    for g in geoms:
        if g is None or g.is_empty:
            continue
        parts.extend(g.geoms if hasattr(g, "geoms") else [g])
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    kinds = {p.geom_type for p in parts}
    if kinds == {"LineString"}:
        return MultiLineString(parts)
    if kinds == {"Polygon"}:
        return MultiPolygon(parts)
    return GeometryCollection(parts)


def _num(v: float) -> str:
    s = f"{v:.{COORD_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _ring(coords: Iterable[tuple[float, ...]]) -> str:
    return "(" + ", ".join(f"{_num(c[0])} {_num(c[1])}" for c in coords) + ")"


def to_wkt(geom: BaseGeometry) -> str:
    """WKT of a shapely geometry, ``lon lat`` order, up to 7 decimals (1 cm), trailing zeros trimmed."""
    t = geom.geom_type
    if t == "Point":
        return f"POINT({_num(geom.x)} {_num(geom.y)})"
    if t == "LineString":
        return "LINESTRING" + _ring(geom.coords)
    if t == "Polygon":
        return "POLYGON(" + ", ".join(_ring(r.coords) for r in (geom.exterior, *geom.interiors)) + ")"
    if t == "MultiLineString":
        return "MULTILINESTRING(" + ", ".join(_ring(g.coords) for g in geom.geoms) + ")"
    if t == "MultiPolygon":
        polys = (
            "(" + ", ".join(_ring(r.coords) for r in (p.exterior, *p.interiors)) + ")" for p in geom.geoms
        )
        return "MULTIPOLYGON(" + ", ".join(polys) + ")"
    if t == "MultiPoint":
        return "MULTIPOINT(" + ", ".join(f"({_num(p.x)} {_num(p.y)})" for p in geom.geoms) + ")"
    if t == "GeometryCollection":
        return "GEOMETRYCOLLECTION(" + ", ".join(to_wkt(g) for g in geom.geoms) + ")"
    raise ValueError(f"unsupported geometry type {t}")


# ---------------------------------------------------------------------------------------------------
# Reading the geometry from the PBF (build time, read-only)
# ---------------------------------------------------------------------------------------------------
@dataclass
class GeometryStats:
    by_source: Counter[str] = field(default_factory=Counter)
    by_type: Counter[str] = field(default_factory=Counter)
    invalid: list[str] = field(default_factory=list)  # records whose geometry is not valid (kept as in OSM)
    missing_members: list[str] = field(default_factory=list)
    fallback_point: list[str] = field(default_factory=list)
    rep_point_checked: int = 0
    rep_point_mismatch: list[str] = field(default_factory=list)  # jsonl lat/lon != centroid of the way nodes


def _unique_centroid(nodes: Iterable[tuple[int, float, float]]) -> tuple[float, float] | None:
    uniq = {nid: (lon, lat) for nid, lon, lat in nodes}
    if not uniq:
        return None
    ids = sorted(uniq)
    n = len(ids)
    return math.fsum(uniq[i][0] for i in ids) / n, math.fsum(uniq[i][1] for i in ids) / n


def read_geometries(
    pbf_path: str | Path,
    records: Sequence[Mapping[str, Any]],
    boundary_polygons: Mapping[str, BaseGeometry] | None = None,
) -> tuple[dict[str, GeomInfo], GeometryStats]:
    """Full geometry of every record from the PBF (``osm_id`` -> :class:`GeomInfo`). Read-only, deterministic.

    ``boundary_polygons`` (``"relation/<id>" -> polygon``) supplies the assembled administrative boundaries;
    a record not in the result has no geometry here and falls back to its representative point.
    """
    import osmium  # build-time dependency

    pbf = str(pbf_path)
    boundary = dict(boundary_polygons or {})
    stats = GeometryStats()
    node_rec: set[int] = set()
    way_need: set[int] = set()
    rel_need: set[int] = set()
    for r in records:
        typ, _, num = str(r["osm_id"]).partition("/")
        if typ == "node":
            node_rec.add(int(num))
        elif typ == "way":
            way_need.add(int(num))
        elif typ == "relation" and r["osm_id"] not in boundary:
            rel_need.add(int(num))
        if r.get("kind") == "street":
            for m in r.get("members") or ():
                mt, _, mn = str(m).partition("/")
                if mt == "way":
                    way_need.add(int(mn))
                elif mt == "relation" and f"relation/{mn}" not in boundary:
                    rel_need.add(int(mn))

    rel_info: dict[int, tuple[dict[str, str], list[tuple[str, int, str]]]] = {}
    for rel in osmium.FileProcessor(pbf, osmium.osm.RELATION):
        if rel.id in rel_need:
            rel_info[rel.id] = (dict(rel.tags), [(m.type, m.ref, m.role) for m in rel.members])
    for tags, members in rel_info.values():
        if tags.get("type") in AREA_RELATION_TYPES:
            way_need.update(ref for t, ref, _ in members if t == "w")

    node_loc: dict[int, tuple[float, float]] = {}
    way_nodes: dict[int, list[tuple[int, float, float]]] = {}
    way_tags: dict[int, dict[str, str]] = {}
    for obj in osmium.FileProcessor(pbf, osmium.osm.NODE | osmium.osm.WAY).with_locations():
        if obj.is_node():
            if obj.id in node_rec and obj.location.valid():
                node_loc[obj.id] = (obj.location.lon, obj.location.lat)
        elif obj.id in way_need:
            way_nodes[obj.id] = [(n.ref, n.lon, n.lat) for n in obj.nodes if n.location.valid()]
            way_tags[obj.id] = {t.k: t.v for t in obj.tags}

    def way_geom(wid: int) -> BaseGeometry | None:
        nodes = way_nodes.get(wid)
        return None if nodes is None else way_geometry(way_tags[wid], [(x, y) for _, x, y in nodes])

    def relation_geom(rid: int) -> GeomInfo | None:
        tags, members = rel_info.get(rid, ({}, []))
        if tags.get("type") not in AREA_RELATION_TYPES:
            return None
        outer = [
            [(x, y) for _, x, y in way_nodes[ref]]
            for t, ref, role in members
            if t == "w" and ref in way_nodes and role in ("outer", "")
        ]
        inner = [
            [(x, y) for _, x, y in way_nodes[ref]]
            for t, ref, role in members
            if t == "w" and ref in way_nodes and role == "inner"
        ]
        geom = multipolygon_geometry(outer, inner)
        return None if geom is None else GeomInfo(geom, "osm-relation-multipolygon")

    out: dict[str, GeomInfo] = {}
    for r in records:
        oid = str(r["osm_id"])
        typ, _, num = oid.partition("/")
        info: GeomInfo | None = None
        if oid in boundary:
            info = GeomInfo(boundary[oid], "osm-admin-boundary")
        elif r.get("kind") == "street" and r.get("members"):
            parts: list[BaseGeometry] = []
            nodes_all: list[tuple[int, float, float]] = []
            for m in r["members"]:
                mt, _, mn = str(m).partition("/")
                g: BaseGeometry | None = None
                if mt == "way":
                    g = way_geom(int(mn))
                    nodes_all.extend(way_nodes.get(int(mn), ()))
                elif mt == "relation":
                    ri = relation_geom(int(mn))
                    g = None if ri is None else ri.geom
                if g is None:
                    stats.missing_members.append(f"{oid}:{m}")
                else:
                    parts.append(g)
            merged = combine_geometries(parts)
            if merged is not None:
                info = GeomInfo(merged, "osm-street-members")
            if all(str(m).startswith("way/") for m in r["members"]):
                _check_rep(stats, r, _unique_centroid(nodes_all))
        elif typ == "node":
            if int(num) in node_loc:
                info = GeomInfo(Point(*node_loc[int(num)]), "osm-node")
        elif typ == "way":
            g = way_geom(int(num))
            if g is not None:
                info = GeomInfo(g, "osm-way")
            _check_rep(stats, r, _unique_centroid(way_nodes.get(int(num), ())))
        elif typ == "relation":
            info = relation_geom(int(num))
        if info is not None and not info.geom.is_valid:
            stats.invalid.append(oid)
        if info is not None:
            out[oid] = info
    return out, stats


def _check_rep(stats: GeometryStats, rec: Mapping[str, Any], centre: tuple[float, float] | None) -> None:
    """The jsonl lat/lon of a way/street record must be the (rounded) mean of its unique nodes."""
    if centre is None:
        return
    stats.rep_point_checked += 1
    if abs(round(centre[0], 6) - rec["lon"]) > 1e-9 or abs(round(centre[1], 6) - rec["lat"]) > 1e-9:
        stats.rep_point_mismatch.append(str(rec["osm_id"]))


# ---------------------------------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------------------------------
def _s(value: Any) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _geom_uri(oid: str) -> URIRef:
    return FULLGEOM_NS[quote(oid, safe="")]


def _add_vocabulary(g: Graph) -> None:
    """Declarations of the terms added by this module (everything else is declared in ``geoloc.kg``)."""
    decl: list[tuple[URIRef, URIRef, str]] = [
        (
            GZ.fullGeometry,
            RDF.Property,
            "Full geometry (WKT) of a feature; the point read by geoloc.kg is geo:hasGeometry.",
        ),
        (
            GZ.hasSettlement,
            RDF.Property,
            "A settlement that has at least one gazetteer record in this municipality.",
        ),
        (GZ.placeRecord, RDF.Property, "The gazetteer record (place) that describes this municipality."),
        (
            GZ.streetName,
            RDF.Property,
            "The street of an address/POI, as written in the gazetteer (homoglyphs folded).",
        ),
        (GZ.postcode, RDF.Property, "addr:postcode."),
        (GZ.nameSq, RDF.Property, "names.name:sq (Albanian name), as in the OSM tag."),
        (GZ.nameEn, RDF.Property, "names.name:en."),
        (GZ.oldName, RDF.Property, "names.old_name (former name, often of a street)."),
        (GZ.altName, RDF.Property, "names.alt_name."),
        (
            GZ.category,
            RDF.Property,
            'Main OSM category tags of the object as "key=value" (amenity, shop, building, highway, ...).',
        ),
        (GZ.memberOsmId, RDF.Property, "OSM way/relation that was merged into this street record."),
        (
            GZ.geometrySource,
            RDF.Property,
            "How the geometry was obtained (osm-node, osm-way, osm-relation-multipolygon, ...).",
        ),
        (GZ.recordCount, RDF.Property, "Number of gazetteer records in the file."),
        (GZ.jsonlSha256, RDF.Property, "SHA-256 of the gazetteer.jsonl this file was built with."),
        (GZ.Gazetteer, RDFS.Class, "The gazetteer dataset (this file)."),
    ]
    for term, kind, comment in decl:
        g.add((term, RDF.type, kind))
        g.add((term, RDFS.comment, Literal(comment, lang="en")))
    g.add((GZ.fullGeometry, RDFS.subPropertyOf, GEO.hasGeometry))
    for cls in (GZ.Address, GZ.POI, GZ.StreetSegment, GZ.Place):
        g.add((cls, RDFS.subClassOf, GEO.Feature))


def _add_dataset(g: Graph, n_records: int, jsonl_sha256: str | None) -> None:
    d = DATASET_URI
    g.add((d, RDF.type, GZ.Gazetteer))
    g.add(
        (d, DCTERMS.title, Literal("Најди ја адресата – газетир на Град Скопје (RDF, GeoSPARQL)", lang="mk"))
    )
    g.add(
        (
            d,
            DCTERMS.title,
            Literal("Find the address – gazetteer of the City of Skopje (RDF, GeoSPARQL)", lang="en"),
        )
    )
    g.add((d, DCTERMS.license, ODBL_URI))
    g.add((d, DCTERMS.rights, Literal(RIGHTS_TEXT)))
    g.add(
        (d, DCTERMS.bibliographicCitation, Literal(f"{RIGHTS_TEXT}, {LICENSE_TEXT}; see {OSM_COPYRIGHT_URI}"))
    )
    g.add((d, DCTERMS.source, GEOFABRIK_URI))
    g.add(
        (
            d,
            DCTERMS.provenance,
            Literal(
                f"Derived from the Geofabrik extract {PBF_NAME} (data of {PBF_TIMESTAMP}, "
                f"SHA-256 {PBF_SHA256}); "
                "records selected inside the City of Skopje; geometry from the same extract.",
                lang="en",
            ),
        )
    )
    g.add((d, DCTERMS.issued, Literal(ISSUED, datatype=XSD.date)))
    g.add((d, DCTERMS.modified, Literal(ISSUED, datatype=XSD.date)))
    g.add((d, RDFS.seeAlso, METADATA_DATASET_URI))
    g.add((d, GZ.recordCount, Literal(n_records, datatype=XSD.integer)))
    if jsonl_sha256:
        g.add((d, GZ.jsonlSha256, Literal(jsonl_sha256)))


def build_full_graph(
    records: Sequence[Mapping[str, Any]],
    geometries: Mapping[str, GeomInfo] | None = None,
    *,
    jsonl_sha256: str | None = None,
) -> tuple[Graph, GeometryStats]:
    """The graph of ``geoloc.kg.build_graph(records)`` plus the extra triples of this module."""
    geometries = geometries or {}
    g = build_graph([dict(r) for r in records])
    g.bind("gz", GZ)
    stats = GeometryStats()
    _add_vocabulary(g)
    _add_dataset(g, len(records), jsonl_sha256)
    pairs: set[tuple[str, str]] = set()
    muni_record: dict[str, str] = {}
    for rec in records:
        oid = _s(rec.get("osm_id"))
        if not oid:
            continue
        u = REC[quote(oid, safe="")]
        kind = rec.get("kind")
        names = rec.get("names") if isinstance(rec.get("names"), dict) else {}
        tags = rec.get("tags") if isinstance(rec.get("tags"), dict) else {}
        muni, settle = _s(rec.get("municipality")), _s(rec.get("settlement"))
        if muni and settle:
            pairs.add((muni, settle))
        if (
            kind == "place"
            and oid.startswith("relation/")
            and tags.get("boundary") == "administrative"
            and _s(names.get("name"))
        ):
            muni_record[_s(names["name"])] = oid
        g.add((u, RDF.type, GEO.Feature))
        if _s(rec.get("street")):
            g.add((u, GZ.streetName, Literal(_s(rec["street"]))))
        if _s(rec.get("postcode")):
            g.add((u, GZ.postcode, Literal(_s(rec["postcode"]))))
        for key, prop in _NAME_PROPS.items():
            if _s(names.get(key)):
                g.add((u, prop, Literal(_s(names[key]))))
        for key in CATEGORY_KEYS:
            if _s(tags.get(key)):
                g.add((u, GZ.category, Literal(f"{key}={_s(tags[key])}")))
        for m in rec.get("members") or ():
            g.add((u, GZ.memberOsmId, Literal(str(m))))
        info = geometries.get(oid)
        if info is None:
            info = GeomInfo(Point(float(rec["lon"]), float(rec["lat"])), "representative-point")
            stats.fallback_point.append(oid)
        stats.by_source[info.source] += 1
        stats.by_type[info.geom.geom_type] += 1
        fg = _geom_uri(oid)
        g.add((u, GZ.fullGeometry, fg))
        g.add((fg, RDF.type, GEO.Geometry))
        g.add((fg, RDF.type, _SF_CLASS[info.geom.geom_type]))
        g.add((fg, GEO.asWKT, Literal(to_wkt(info.geom), datatype=GEO.wktLiteral)))
        g.add((fg, GZ.geometrySource, Literal(info.source)))
    for muni, settle in sorted(pairs):
        g.add((MUNI_NS[quote(muni, safe="")], GZ.hasSettlement, SETTLE_NS[quote(settle, safe="")]))
    for muni, oid in sorted(muni_record.items()):
        mu = MUNI_NS[quote(muni, safe="")]
        g.add((mu, GZ.placeRecord, REC[quote(oid, safe="")]))
        if oid in geometries:
            g.add((mu, GZ.fullGeometry, _geom_uri(oid)))
    return g, stats


# ---------------------------------------------------------------------------------------------------
# Deterministic Turtle writer
# ---------------------------------------------------------------------------------------------------
_PREFIXES: tuple[tuple[str, str], ...] = (
    ("rdf", str(RDF)),
    ("rdfs", str(RDFS)),
    ("xsd", str(XSD)),
    ("dcterms", str(DCTERMS)),
    ("geo", str(GEO)),
    ("sf", str(SF)),
    ("gz", str(GZ)),
    ("rec", str(REC)),
    ("rgeom", str(RGEOM_NS)),
    ("fgeom", str(FULLGEOM_NS)),
    ("street", str(STREET_NS)),
    ("muni", str(MUNI_NS)),
    ("settle", str(SETTLE_NS)),
)
_PREFIX_BY_LEN = sorted(_PREFIXES, key=lambda p: -len(p[1]))
_LOCAL = re.compile(r"^(?:[A-Za-z0-9_]|%[0-9A-F]{2})(?:[A-Za-z0-9_-]|%[0-9A-F]{2})*$")
_ESC = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}
_INT = re.compile(r"^-?[0-9]+$")


def _quote(text: str) -> str:
    out = []
    for ch in text:
        if ch in _ESC:
            out.append(_ESC[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _iri(uri: str) -> str:
    for name, ns in _PREFIX_BY_LEN:
        if uri.startswith(ns):
            local = uri[len(ns) :]
            if _LOCAL.match(local):
                return f"{name}:{local}"
    return f"<{uri}>"


def term_n3(t: Node) -> str:
    """Turtle form of a term (IRIs and literals only; this graph has no blank nodes)."""
    if isinstance(t, URIRef):
        return _iri(str(t))
    if isinstance(t, Literal):
        lex = str(t)
        if t.language:
            return f"{_quote(lex)}@{t.language}"
        if t.datatype is None:
            return _quote(lex)
        if t.datatype == XSD.integer and _INT.match(lex):
            return lex
        return f"{_quote(lex)}^^{_iri(str(t.datatype))}"
    raise TypeError(f"unsupported term {t!r}")


def _subject_rank(s: str) -> int:
    for rank, ns in enumerate(
        (
            str(GZ),
            str(DATASET_URI),
            str(MUNI_NS),
            str(SETTLE_NS),
            str(STREET_NS),
            str(RGEOM_NS),
            str(FULLGEOM_NS),
            str(REC),
        )
    ):
        if s.startswith(ns):  # REC is last: it is a prefix of the two geometry namespaces tested before it
            return rank
    return 99


def header_comment(n_records: int) -> str:
    return (
        "# gazetteer.ttl - the gazetteer of the City of Skopje as RDF with GeoSPARQL geometry.\n"
        f"# {RIGHTS_TEXT}. Data licensed under the {LICENSE_TEXT}: https://opendatacommons.org/licenses/odbl/1-0/\n"
        f"# Source: Geofabrik extract {PBF_NAME} (data of {PBF_TIMESTAMP}), SHA-256 {PBF_SHA256}\n"
        "# Share-alike: anything derived from this file must be published under the same licence.\n"
        f"# Records: {n_records}. Companion of gazetteer.jsonl (same records and osm_id values; "
        "the jsonl keeps all OSM tags).\n"
        "# Vocabulary: gz: = https://r1.example.org/gazetteer# (temporary domain), geo: = GeoSPARQL,\n"
        "# sf: = OGC Simple Features.\n"
        "# geo:hasGeometry is the representative POINT (= lat/lon of the jsonl);\n"
        "# gz:fullGeometry is the full WKT geometry.\n"
        "# Generated by scripts/build_gazetteer_ttl.py; deterministic, do not edit.\n"
    )


def serialise(graph: Graph, path: str | Path, *, n_records: int) -> int:
    """Write ``graph`` to ``path`` as Turtle (UTF-8, LF), deterministically. Returns the byte size."""
    cache: dict[Node, str] = {}

    def n3(t: Node) -> str:
        s = cache.get(t)
        if s is None:
            s = cache[t] = term_n3(t)
        return s

    by_subject: dict[URIRef, dict[URIRef, list[str]]] = {}
    for s, p, o in graph:
        by_subject.setdefault(s, {}).setdefault(p, []).append(n3(o))
    order = sorted(by_subject, key=lambda s: (_subject_rank(str(s)), str(s)))
    rdf_type = RDF.type
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(header_comment(n_records))
        fh.write("\n")
        for name, ns in _PREFIXES:
            fh.write(f"@prefix {name}: <{ns}> .\n")
        fh.write("\n")
        for s in order:
            preds = by_subject[s]
            lines: list[str] = []
            if rdf_type in preds:
                lines.append("a " + ", ".join(sorted(preds[rdf_type])))
            for p in sorted(preds, key=lambda x: n3(x)):
                if p != rdf_type:
                    lines.append(f"{n3(p)} " + ", ".join(sorted(preds[p])))
            fh.write(n3(s) + " " + " ;\n    ".join(lines) + " .\n\n")
    return Path(path).stat().st_size


def verify_roundtrip(graph: Graph, path: str | Path) -> str:
    """Parse the written file and compare it triple by triple with ``graph``. Empty string if identical."""
    parsed = Graph()
    parsed.parse(str(path), format="turtle")
    want, got = set(graph), set(parsed)
    if want == got:
        return ""
    return f"{len(want - got)} triples missing and {len(got - want)} unexpected after parsing {path}"
