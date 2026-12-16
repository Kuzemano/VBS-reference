"""Knowledge graph of the gazetteer (P5, hybrid layer): an rdflib graph queried with SPARQL.

The hybrid submission is **IR + KG** (Predlog.md section 4.2). The IR component (``geoloc.retrieval.pure``)
proposes candidates; this module is the second declared technology: the gazetteer as RDF, with the hierarchy
municipality -> settlement -> street -> object (Predlog.md section 3.1), queried by SPARQL with a
GeoSPARQL-style distance function. The graph is built once at startup:

* from ``<input>/gazetteer/gazetteer.ttl`` when it exists, is at most ``MAX_TTL_BYTES`` (64 MB), declares our
  namespace in its first 64 KB (a cheap scan before the parse), parses, and uses this vocabulary (checked:
  nearly every gazetteer record must be found by its ``gz:osmId`` and the street links must be present); the
  organisers' file may use a different vocabulary, in which case the reason is logged and the jsonl build
  is used, nothing is guessed;
* otherwise from ``gazetteer.jsonl`` with the explicit vocabulary below (schema fields only, never
  ``tags`` or ``members``).

Vocabulary (``gz:`` = https://r1.example.org/gazetteer#, ``geo:`` = GeoSPARQL)::

    classes     gz:Municipality gz:Settlement gz:Street gz:StreetSegment gz:Address gz:POI gz:Place
    hierarchy   object gz:inMunicipality M ; object gz:inSettlement S
                gz:Street gz:inMunicipality M (one or more) ; gz:inSettlement S
                address|POI gz:onStreet gz:Street ; gz:StreetSegment gz:segmentOf gz:Street
                (a gz:Street is one normalised street name inside one settlement, split where two stretches
                lie more than ``STREET_GAP_M`` = 1000 m apart; it exists even when the gazetteer has no way
                record for it, e.g. for 518 addresses; its municipalities are those of its members)
    literals    gz:osmId gz:name gz:nameNorm gz:aliasNorm gz:streetKey gz:streetAlias gz:hasHouseNumber
                gz:houseNum (xsd:integer) gz:houseSuffix (folded letter or "") gz:houseParity (0/1)
                gz:lat gz:lon (xsd:double)
    geometry    object geo:hasGeometry G ; G geo:asWKT "POINT(lon lat)"^^geo:wktLiteral

SPARQL custom function ``geof:distance(wkt1, wkt2[, unit])`` (metres, Haversine) is registered with rdflib's
function mechanism; computing a distance is an allowed helper, the selection stays in the query.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.operators import register_custom_function

from geoloc.geo import haversine_m, parse_housenumber
from geoloc.normalize import analyze

log = logging.getLogger(__name__)

GZ = Namespace("https://r1.example.org/gazetteer#")
GEO = Namespace("http://www.opengis.net/ont/geosparql#")
GEOF = Namespace("http://www.opengis.net/def/function/geosparql/")
REC = Namespace("https://r1.example.org/gazetteer/rec/")
STREET_NS = Namespace("https://r1.example.org/gazetteer/street/")
MUNI_NS = Namespace("https://r1.example.org/gazetteer/municipality/")
SETTLE_NS = Namespace("https://r1.example.org/gazetteer/settlement/")
QUERY_NS = Namespace(
    "https://r1.example.org/gazetteer/query/"
)  # transient candidate sets (see ``_candidate_set``)
_PREFIXES = f"""
PREFIX gz: <{GZ}>
PREFIX geo: <{GEO}>
PREFIX geof: <{GEOF}>
PREFIX rdfs: <{RDFS}>
PREFIX xsd: <{XSD}>
"""
# Street-type words that are not part of the identity of a street ("Бул. Илинден" and "Илинден" are one road).
TYPE_WORDS = frozenset({"bulevar", "kej", "plostad"})
MAX_TTL_BYTES = 64 * 1024 * 1024  # a larger file is not parsed (build time budget); the jsonl build is used
PREFIX_SCAN_BYTES = 64 * 1024  # the vocabulary must be declared in the head of the file
_KIND_CLASS = {"address": GZ.Address, "street": GZ.StreetSegment, "place": GZ.Place}


# ---------------------------------------------------------------------------------------------------
# geof:distance
# ---------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1 << 16)
def _wkt_lonlat(text: str) -> tuple[float, float] | None:
    s = text.strip()
    if not s.upper().startswith("POINT"):
        return None
    inner = s[s.find("(") + 1 : s.rfind(")")].split()
    if len(inner) < 2:
        return None
    try:
        return float(inner[0]), float(inner[1])
    except ValueError:
        return None


def geof_distance(a: Any, b: Any, unit: Any = None) -> Literal:
    """``geof:distance`` for WKT points (metres). Unknown or malformed geometry gives +infinity (no match)."""
    pa, pb = _wkt_lonlat(str(a)), _wkt_lonlat(str(b))
    if pa is None or pb is None:
        return Literal(float("inf"), datatype=XSD.double)
    return Literal(haversine_m(pa[1], pa[0], pb[1], pb[0]), datatype=XSD.double)


def register_functions() -> None:
    """Register ``geof:distance`` with rdflib (idempotent)."""
    register_custom_function(GEOF.distance, geof_distance, override=True, raw=False)


register_functions()


# ---------------------------------------------------------------------------------------------------
# Building the graph
# ---------------------------------------------------------------------------------------------------
def street_key(rec: dict[str, Any]) -> str:
    """Normalised street name of a record, type words removed (the identity of a street)."""
    names = rec.get("names")
    nm = names.get("name") if isinstance(names, dict) else None
    street = rec.get("street")
    if rec.get("kind") == "street":
        street = street or nm
    return " ".join(t for t in analyze(street if isinstance(street, str) else "") if t not in TYPE_WORDS)


def _s(value: Any) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


STREET_GAP_M = (
    1000.0  # same-named stretches further apart than this are different streets (train sweep 500/1000/2000)
)


def _components(records: Sequence[dict[str, Any]], idx: list[int]) -> list[list[int]]:
    """Single-linkage components (gap ``STREET_GAP_M``) of the records ``idx``, in a deterministic order."""
    if len(idx) == 1:
        return [idx]
    import numpy as np
    from scipy.spatial import cKDTree

    pts = np.array(
        [
            [(records[i]["lon"] - 21.43) * 111194.9266 * 0.7431, (records[i]["lat"] - 42.0) * 111194.9266]
            for i in idx
        ]
    )
    parent = list(range(len(idx)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in sorted(cKDTree(pts).query_pairs(STREET_GAP_M)):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    comps: dict[int, list[int]] = {}
    for j, i in enumerate(idx):
        comps.setdefault(find(j), []).append(i)
    return sorted(
        comps.values(), key=lambda c: (min(records[i]["lat"] for i in c), min(records[i]["lon"] for i in c))
    )


def _alias_carriers(
    records: Sequence[dict[str, Any]],
    street_of_row: dict[int, tuple[str, str, int]],
    street_alias: dict[tuple[str, str, int], dict[str, str]],
) -> None:
    """Aliases (``old_name``, ``name:sq``, ...) of records that are not in a street entity but are *named*
    like one, whatever their ``kind`` label (a way tagged as a place or a POI): they join the nearest entity
    of the same normalised name in the same settlement, within ``STREET_GAP_M``. Name equality only."""
    members: dict[tuple[str, str, int], list[int]] = {}
    by_key: dict[tuple[str, str], list[tuple[str, str, int]]] = {}
    for i, sk in street_of_row.items():
        members.setdefault(sk, []).append(i)
    for sk in sorted(members):
        by_key.setdefault((sk[0], sk[1]), []).append(sk)
    for i, rec in enumerate(records):
        names = rec.get("names")
        if (
            i in street_of_row
            or rec.get("kind") == "address"
            or not isinstance(names, dict)
            or not _s(names.get("name"))
        ):
            continue
        key = " ".join(t for t in analyze(names["name"]) if t not in TYPE_WORDS)
        cands = by_key.get((key, _s(rec.get("settlement"))))
        if not key or not cands:
            continue
        gaps = {
            sk: min(
                haversine_m(records[i]["lat"], records[i]["lon"], records[j]["lat"], records[j]["lon"])
                for j in members[sk]
            )
            for sk in cands
        }
        best = min(cands, key=lambda sk: (gaps[sk], sk))
        if gaps[best] > STREET_GAP_M:
            continue
        for k in sorted(names):
            if k != "name" and _s(names[k]):
                ak = " ".join(t for t in analyze(names[k]) if t not in TYPE_WORDS)
                if ak and ak != key:
                    street_alias[best].setdefault(ak, names[k])


def _wkt(lat: float, lon: float) -> Literal:
    return Literal(f"POINT({lon:.7f} {lat:.7f})", datatype=GEO.wktLiteral)


def build_graph(records: Sequence[dict[str, Any]]) -> Graph:
    """The gazetteer as RDF (see the module docstring). Deterministic; schema fields only."""
    g = Graph()
    g.bind("gz", GZ)
    g.bind("geo", GEO)
    add = g.add
    munis: set[str] = set()
    settles: set[str] = set()
    # street entities: one normalised name inside one settlement, split where two stretches lie further apart
    # than STREET_GAP_M (two different streets with the same name); the municipalities are the members' own
    groups: dict[tuple[str, str], list[int]] = {}
    for i, rec in enumerate(records):
        muni, settle = _s(rec.get("municipality")), _s(rec.get("settlement"))
        if muni:
            munis.add(muni)
        if settle:
            settles.add(settle)
        if rec.get("kind") == "place":
            continue
        key = street_key(rec)
        if key:
            groups.setdefault((key, settle), []).append(i)
    street_of_row: dict[int, tuple[str, str, int]] = {}
    street_alias: dict[tuple[str, str, int], dict[str, str]] = {}
    street_label: dict[tuple[str, str, int], str] = {}
    street_munis: dict[tuple[str, str, int], set[str]] = {}
    for (key, settle), idx in sorted(groups.items()):
        comps = _components(records, idx)
        for n_comp, comp in enumerate(comps):
            sk = (key, settle, n_comp)
            slot = street_alias.setdefault(sk, {})
            street_munis[sk] = {_s(records[i].get("municipality")) for i in comp} - {""}
            for i in comp:
                rec = records[i]
                street_of_row[i] = sk
                street_label.setdefault(sk, _s(rec.get("street")) or _s((rec.get("names") or {}).get("name")))
                if rec.get("kind") == "street":
                    names = rec.get("names") if isinstance(rec.get("names"), dict) else {}
                    for k in sorted(names):
                        if k != "name" and _s(names[k]):
                            ak = " ".join(t for t in analyze(names[k]) if t not in TYPE_WORDS)
                            if ak and ak != key:
                                slot.setdefault(ak, names[k])
    _alias_carriers(records, street_of_row, street_alias)
    for m in sorted(munis):
        u = MUNI_NS[quote(m, safe="")]
        add((u, RDF.type, GZ.Municipality))
        add((u, RDFS.label, Literal(m)))
    for s in sorted(settles):
        u = SETTLE_NS[quote(s, safe="")]
        add((u, RDF.type, GZ.Settlement))
        add((u, RDFS.label, Literal(s)))

    def street_uri(sk: tuple[str, str, int]) -> URIRef:
        return STREET_NS[quote(f"{sk[0]}|{sk[1]}|{sk[2]}", safe="")]

    for sk in sorted(street_alias):
        key, settle, _ = sk
        u = street_uri(sk)
        add((u, RDF.type, GZ.Street))
        add((u, GZ.name, Literal(street_label[sk])))
        add((u, GZ.streetKey, Literal(key)))
        for ak in sorted(street_alias[sk]):
            add((u, GZ.streetAlias, Literal(ak)))
        for muni in sorted(street_munis[sk]):
            add((u, GZ.inMunicipality, MUNI_NS[quote(muni, safe="")]))
        if settle:
            add((u, GZ.inSettlement, SETTLE_NS[quote(settle, safe="")]))

    for row, rec in enumerate(records):
        oid = rec.get("osm_id")
        if not isinstance(oid, str) or not oid:
            continue
        u = REC[quote(oid, safe="")]
        kind = rec.get("kind")
        add((u, RDF.type, _KIND_CLASS.get(kind, GZ.POI)))
        add((u, GZ.osmId, Literal(oid)))
        lat, lon = float(rec["lat"]), float(rec["lon"])
        add((u, GZ.lat, Literal(lat, datatype=XSD.double)))
        add((u, GZ.lon, Literal(lon, datatype=XSD.double)))
        geom = REC["geom/" + quote(oid, safe="")]
        add((u, GEO.hasGeometry, geom))
        add((geom, GEO.asWKT, _wkt(lat, lon)))
        muni, settle = _s(rec.get("municipality")), _s(rec.get("settlement"))
        if muni:
            add((u, GZ.inMunicipality, MUNI_NS[quote(muni, safe="")]))
        if settle:
            add((u, GZ.inSettlement, SETTLE_NS[quote(settle, safe="")]))
        names = rec.get("names") if isinstance(rec.get("names"), dict) else {}
        norm_seen: set[str] = set()
        if _s(names.get("name")) and kind != "street":
            add((u, GZ.name, Literal(names["name"])))
        for k in sorted(names):
            if not _s(names[k]) or kind == "street":
                continue
            nk = " ".join(analyze(names[k]))
            if nk and nk not in norm_seen:
                norm_seen.add(nk)
                add((u, GZ.nameNorm if k == "name" else GZ.aliasNorm, Literal(nk)))
        sk = street_of_row.get(row)
        if sk is not None:
            add((u, GZ.segmentOf if kind == "street" else GZ.onStreet, street_uri(sk)))
        hn_raw = rec.get("housenumber")
        if kind != "street" and hn_raw not in (None, ""):
            add((u, GZ.hasHouseNumber, Literal(str(hn_raw))))
            hn = parse_housenumber(hn_raw)
            if hn is not None:
                add((u, GZ.houseNum, Literal(hn.num, datatype=XSD.integer)))
                add((u, GZ.houseSuffix, Literal(hn.suffix)))
                add((u, GZ.houseParity, Literal(hn.num % 2, datatype=XSD.integer)))
    return g


def _prefix_scan(path: Path) -> str:
    """Cheap check before a full parse: the head of the file must declare our namespace.

    Returns the reason to skip the file, or an empty string. A file that never mentions the gazetteer
    namespace in its first ``PREFIX_SCAN_BYTES`` cannot use this vocabulary (Turtle declares prefixes first).
    """
    with open(path, "rb") as fh:
        head = fh.read(PREFIX_SCAN_BYTES).decode("utf-8", errors="replace")
    if str(GZ) not in head:
        return f"no declaration of <{GZ}> in the first {PREFIX_SCAN_BYTES >> 10} KB"
    return ""


def _compatible(graph: Graph, records: Sequence[dict[str, Any]]) -> str:
    """Empty string if ``graph`` uses this vocabulary for (nearly) every record, else the reason."""
    n = len(records)
    q = prepareQuery(
        _PREFIXES
        + "SELECT (COUNT(DISTINCT ?o) AS ?n) WHERE {"
        + " ?o gz:osmId ?id ; gz:lat ?la ; gz:lon ?lo ; geo:hasGeometry ?g }"
    )
    found = int(next(iter(graph.query(q)))[0])
    if n and found < 0.99 * n:
        return f"only {found} of {n} gazetteer records are described with the gz: vocabulary"
    n_street = int(
        next(
            iter(
                graph.query(prepareQuery(_PREFIXES + "SELECT (COUNT(?x) AS ?n) WHERE { ?x gz:onStreet ?s }"))
            )
        )[0]
    )
    if n_street == 0 and any(r.get("kind") == "address" for r in records):
        return "no gz:onStreet links"
    return ""


# ---------------------------------------------------------------------------------------------------
# The KG object
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Row:
    """One object returned by a SPARQL query (``row`` = gazetteer row index, -1 if unknown)."""

    row: int
    lat: float
    lon: float
    num: int = 0
    suffix: str = ""


@dataclass
class StreetInfo:
    uri: URIRef
    key: str
    aliases: tuple[str, ...]
    municipalities: tuple[str, ...]
    settlement: str
    members: list[int] = field(default_factory=list)


class GazetteerKG:
    """The graph plus its prepared SPARQL queries and the row/street indexes materialised from it."""

    def __init__(
        self, graph: Graph, records: Sequence[dict[str, Any]], source: str = "jsonl", note: str = ""
    ) -> None:
        self.graph = graph
        self.records = records
        self.source = source
        self.note = note
        self.timings: dict[str, float] = {}
        self._prepare()
        t = time.perf_counter()
        self._materialise()
        self.timings["materialise_s"] = time.perf_counter() - t
        self._cache: dict[Any, Any] = {}
        self._counter = 0

    # ------------------------------------------------------------------------------------------
    @classmethod
    def build(cls, records: Sequence[dict[str, Any]], ttl_path: Path | None = None) -> GazetteerKG:
        """Load ``ttl_path`` when it exists and uses this vocabulary, else build from ``records``."""
        note = ""
        if ttl_path is not None:
            g: Graph | None = None
            try:
                if not ttl_path.is_file():
                    note = f"{ttl_path} not found"
                elif ttl_path.stat().st_size > MAX_TTL_BYTES:
                    mb, limit = ttl_path.stat().st_size >> 20, MAX_TTL_BYTES >> 20
                    note = f"{ttl_path} is {mb} MB, over the {limit} MB limit"
                else:
                    reason = _prefix_scan(ttl_path)
                    if reason:
                        note = f"{ttl_path} skipped before parsing: {reason}"
                    else:
                        t = time.perf_counter()
                        g = Graph()
                        g.parse(str(ttl_path), format="turtle")
                        reason = _compatible(g, records)
                        if not reason:
                            kg = cls(g, records, "ttl", f"loaded {ttl_path} ({len(g)} triples)")
                            kg.timings["build_s"] = time.perf_counter() - t
                            log.info("KG: %s in %.1f s", kg.note, kg.timings["build_s"])
                            return kg
                        note = f"{ttl_path} parsed but not usable: {reason}"
            except Exception as exc:  # noqa: BLE001 - a broken .ttl must never stop the run
                note = f"{ttl_path} could not be used ({type(exc).__name__}: {str(exc)[:120]})"
            finally:
                del g  # the rejected graph is not kept while the jsonl graph is built
            log.log(
                logging.INFO if "not found" in note else logging.WARNING,
                "KG: %s; building the graph from gazetteer.jsonl instead",
                note,
            )
        t = time.perf_counter()
        g = build_graph(records)
        kg = cls(g, records, "jsonl", note)
        kg.timings["build_s"] = time.perf_counter() - t
        log.info(
            "KG: built %d triples from %d records in %.1f s", len(g), len(records), kg.timings["build_s"]
        )
        return kg

    # ------------------------------------------------------------------------------------------
    def _prepare(self) -> None:
        def pq(*parts: str):
            return prepareQuery(_PREFIXES + " ".join(parts))

        members = "{ ?o gz:onStreet ?street } UNION { ?o gz:segmentOf ?street }"
        number = "?o gz:onStreet ?street ; gz:houseNum ?num ; gz:houseSuffix ?suf ; gz:lat ?lat ; gz:lon ?lon"
        by_key = (
            "?street gz:streetKey ?key . ?o gz:onStreet ?street ; gz:houseNum ?num ; gz:houseSuffix ?suf ;"
        )
        same_side = "?o gz:onStreet ?street ; gz:houseNum ?num ; gz:houseParity ?p ; gz:houseSuffix ?suf ;"
        point = "gz:lat ?lat ; gz:lon ?lon"
        avg = "SELECT (AVG(?lat) AS ?alat) (AVG(?lon) AS ?alon) (COUNT(?o) AS ?n)"
        self.q_exact = pq("SELECT ?o ?lat ?lon ?num ?suf WHERE {", number, "} ORDER BY ?o")
        self.q_samenum = pq("SELECT ?o ?lat ?lon ?num ?suf WHERE {", number, "} ORDER BY ?suf ?o")
        self.q_exact_key = pq("SELECT ?o ?street ?lat ?lon ?num ?suf WHERE {", by_key, point, "} ORDER BY ?o")
        self.q_samenum_key = pq(
            "SELECT ?o ?street ?lat ?lon ?num ?suf WHERE {", by_key, point, "} ORDER BY ?suf ?o"
        )
        self.q_lower = pq(
            "SELECT ?o ?lat ?lon ?num ?suf WHERE {",
            same_side,
            point,
            ". FILTER(?num < ?t) }",
            "ORDER BY DESC(?p = ?tp) DESC(?num) ?suf ?o LIMIT 1",
        )
        self.q_higher = pq(
            "SELECT ?o ?lat ?lon ?num ?suf WHERE {",
            same_side,
            point,
            ". FILTER(?num > ?t) }",
            "ORDER BY DESC(?p = ?tp) ?num ?suf ?o LIMIT 1",
        )
        self.q_near = pq(
            "SELECT ?o ?lat ?lon (geof:distance(?w, ?lw) AS ?d) WHERE {",
            members,
            "?o",
            point,
            ";",
            "geo:hasGeometry/geo:asWKT ?w . ?l geo:hasGeometry/geo:asWKT ?lw .",
            "FILTER(?o != ?l && geof:distance(?w, ?lw) <= ?radius) } ORDER BY ?d ?o",
        )
        self.q_street_members = pq("SELECT ?o ?lat ?lon WHERE {", members, "?o", point, "} ORDER BY ?o")
        self.q_street_avg = pq(avg, "WHERE { ?o gz:onStreet ?street ;", point, "}")
        self.q_street_nearest = pq(
            "SELECT ?o ?lat ?lon WHERE {",
            members,
            "?o",
            point,
            "; geo:hasGeometry/geo:asWKT ?w .",
            "} ORDER BY geof:distance(?w, ?cw) ?o LIMIT 1",
        )
        self.q_muni_avg = pq(
            avg,
            "WHERE { ?o gz:inMunicipality ?m ;",
            point,
            "; a ?c . FILTER(?c = gz:Address || ?c = gz:POI) }",
        )
        self.q_city_avg = pq(avg, "WHERE { ?o", point, "; a ?c . FILTER(?c = gz:Address || ?c = gz:POI) }")
        # expected-loss choice: the candidate with the highest IR-weighted expected official score s(d)
        s_of_d = "IF(?d <= 50, 1.0, IF(?d >= 1000, 0.0, 1.0 - (?d - 50.0) / 950.0))"
        self.q_medoid = pq(
            "SELECT ?a (ROUND(SUM(?wb * ?s) * 1000000) AS ?exp) WHERE {",
            "{ SELECT ?q ?a ?wa WHERE { ?q gz:candidate ?ca . ?ca gz:target ?a .",
            "?a geo:hasGeometry/geo:asWKT ?wa } }",
            "{ SELECT ?q ?wb ?wktb WHERE { ?q gz:candidate ?cb . ?cb gz:target ?b ; gz:irScore ?wb .",
            "?b geo:hasGeometry/geo:asWKT ?wktb } }",
            "BIND(geof:distance(?wa, ?wktb) AS ?d) BIND(" + s_of_d + " AS ?s)",
            "} GROUP BY ?a ORDER BY DESC(?exp) ?a LIMIT 1",
        )
        # candidate streets in the order: place mention matched (municipality + settlement), IR score, name
        self.q_rank_streets = pq(
            "SELECT ?st WHERE { ?q gz:candidate ?c . ?c gz:target ?st ; gz:irScore ?sc .",
            "BIND(IF(EXISTS { ?st gz:inMunicipality ?qm }, 1, 0) +",
            "IF(EXISTS { ?st gz:inSettlement ?qs }, 1, 0) AS ?pm)",
            "} ORDER BY DESC(?pm) DESC(?sc) ?st",
        )
        self.q_name_of = pq("SELECT ?nm ?s WHERE { ?l gz:nameNorm ?nm ; gz:inSettlement ?s }")
        # the sub-select forces the selective name lookup first (the default join order is 1000x slower)
        self.q_same_name = pq(
            "SELECT (COUNT(?x) AS ?n) WHERE { { SELECT ?x WHERE { ?x gz:nameNorm ?nm } }",
            "?x gz:inSettlement ?s }",
        )

    def _materialise(self) -> None:
        """Row indexes read back from the graph with SPARQL (one pass each, at startup)."""
        g = self.graph
        id_to_row = {r.get("osm_id"): i for i, r in enumerate(self.records)}
        n = len(self.records)
        self.uri_to_row: dict[URIRef, int] = {}
        self.row_uri: list[URIRef | None] = [None] * n
        for u, oid in g.query(_PREFIXES + "SELECT ?o ?id WHERE { ?o gz:osmId ?id }"):
            i = id_to_row.get(str(oid))
            if i is not None:
                self.uri_to_row[u] = i
                self.row_uri[i] = u
        # streets
        self.streets: list[StreetInfo] = []
        self.street_index: dict[URIRef, int] = {}
        aliases: dict[URIRef, list[str]] = defaultdict(list)
        for u, a in g.query(_PREFIXES + "SELECT ?s ?a WHERE { ?s gz:streetAlias ?a }"):
            aliases[u].append(str(a))
        muni_of: dict[URIRef, list[str]] = defaultdict(list)
        settle_of: dict[URIRef, str] = {}
        for u, m in g.query(
            _PREFIXES + "SELECT ?s ?m WHERE { ?s a gz:Street ; gz:inMunicipality/rdfs:label ?m }"
        ):
            muni_of[u].append(str(m))
        for u, m in g.query(
            _PREFIXES + "SELECT ?s ?m WHERE { ?s a gz:Street ; gz:inSettlement/rdfs:label ?m }"
        ):
            settle_of[u] = str(m)
        for u, k in sorted(g.query(_PREFIXES + "SELECT ?s ?k WHERE { ?s a gz:Street ; gz:streetKey ?k }")):
            self.street_index[u] = len(self.streets)
            self.streets.append(
                StreetInfo(
                    u,
                    str(k),
                    tuple(sorted(aliases.get(u, []))),
                    tuple(sorted(muni_of.get(u, []))),
                    settle_of.get(u, ""),
                )
            )
        self.street_of = [-1] * n  # onStreet (address / POI)
        self.segment_of = [-1] * n  # segmentOf (street way records)
        for u, s in g.query(_PREFIXES + "SELECT ?o ?s WHERE { ?o gz:onStreet ?s }"):
            i, j = self.uri_to_row.get(u), self.street_index.get(s)
            if i is not None and j is not None:
                self.street_of[i] = j
                self.streets[j].members.append(i)
        for u, s in g.query(_PREFIXES + "SELECT ?o ?s WHERE { ?o gz:segmentOf ?s }"):
            i, j = self.uri_to_row.get(u), self.street_index.get(s)
            if i is not None and j is not None:
                self.segment_of[i] = j
                self.streets[j].members.append(i)
        for st in self.streets:
            st.members.sort()
        # place hierarchy
        self.muni_of_row = [""] * n
        self.settle_of_row = [""] * n
        for u, m in g.query(
            _PREFIXES + "SELECT ?o ?m WHERE { ?o gz:inMunicipality/rdfs:label ?m . ?o gz:osmId ?id }"
        ):
            i = self.uri_to_row.get(u)
            if i is not None:
                self.muni_of_row[i] = str(m)
        for u, m in g.query(
            _PREFIXES + "SELECT ?o ?m WHERE { ?o gz:inSettlement/rdfs:label ?m . ?o gz:osmId ?id }"
        ):
            i = self.uri_to_row.get(u)
            if i is not None:
                self.settle_of_row[i] = str(m)
        # streets by normalised name (name or alias) for exact-name matching
        self.streets_by_name: dict[frozenset[str], list[int]] = defaultdict(list)
        for j, st in enumerate(self.streets):
            for k in (st.key, *st.aliases):
                self.streets_by_name[frozenset(k.split())].append(j)

    # ------------------------------------------------------------------------------------------
    # Prepared-query wrappers
    # ------------------------------------------------------------------------------------------
    def _rows(self, query: Any, bindings: dict[str, Any]) -> list[Row]:
        out: list[Row] = []
        for r in self.graph.query(query, initBindings=bindings):
            d = r.asdict()
            i = self.uri_to_row.get(d["o"], -1)
            out.append(
                Row(
                    i,
                    float(d["lat"]),
                    float(d["lon"]),
                    int(d["num"]) if "num" in d else 0,
                    str(d["suf"]) if "suf" in d else "",
                )
            )
        return out

    def street_uri(self, j: int) -> URIRef:
        return self.streets[j].uri

    def objects_with_number(self, street: int, num: int, suffix: str | None = None) -> list[Row]:
        """Objects on ``street`` with house number ``num`` (and ``suffix`` when given)."""
        b: dict[str, Any] = {"street": self.streets[street].uri, "num": Literal(num, datatype=XSD.integer)}
        if suffix is None:
            return self._rows(self.q_samenum, b)
        b["suf"] = Literal(suffix)
        return self._rows(self.q_exact, b)

    def objects_with_number_on_key(
        self, key: str, num: int, suffix: str | None = None
    ) -> list[tuple[int, Row]]:
        """``(street index, object)`` for the number ``num`` on every street entity whose key is ``key``.

        One SPARQL query for all same-named streets (a village street such as ``Улица 4`` exists in dozens of
        settlements). With ``suffix`` the suffix must match, without it any suffix does.
        """
        b: dict[str, Any] = {"key": Literal(key), "num": Literal(num, datatype=XSD.integer)}
        if suffix is not None:
            b["suf"] = Literal(suffix)
        out: list[tuple[int, Row]] = []
        for r in self.graph.query(
            self.q_exact_key if suffix is not None else self.q_samenum_key, initBindings=b
        ):
            d = r.asdict()
            j = self.street_index.get(d["street"])
            if j is None:
                continue
            row = Row(
                self.uri_to_row.get(d["o"], -1),
                float(d["lat"]),
                float(d["lon"]),
                int(d["num"]),
                str(d["suf"]),
            )
            out.append((j, row))
        return out

    def neighbour(self, street: int, num: int, *, lower: bool) -> Row | None:
        """The nearest lower / higher number on ``street``, same parity first (one SPARQL query)."""
        b = {
            "street": self.streets[street].uri,
            "t": Literal(num, datatype=XSD.integer),
            "tp": Literal(num % 2, datatype=XSD.integer),
        }
        rows = self._rows(self.q_lower if lower else self.q_higher, b)
        return rows[0] if rows else None

    def near_on_street(self, street: int, landmark_row: int, radius_m: float) -> list[Row]:
        """Members of ``street`` within ``radius_m`` of the landmark, nearest first (GeoSPARQL filter)."""
        lu = self.row_uri[landmark_row]
        if lu is None:
            return []
        b = {
            "street": self.streets[street].uri,
            "l": lu,
            "radius": Literal(float(radius_m), datatype=XSD.double),
        }
        return self._rows(self.q_near, b)

    def street_nearest_to_centroid(self, street: int) -> Row | None:
        """Member of ``street`` nearest to the centroid of its addresses/POIs (AVG + distance order)."""
        key = ("street-centroid", street)
        if key in self._cache:
            return self._cache[key]
        res: Row | None = None
        avg = list(self.graph.query(self.q_street_avg, initBindings={"street": self.streets[street].uri}))
        if avg and avg[0]["alat"] is not None and int(avg[0]["n"]) > 0:
            cw = _wkt(float(avg[0]["alat"]), float(avg[0]["alon"]))
            rows = self._rows(self.q_street_nearest, {"street": self.streets[street].uri, "cw": cw})
            res = rows[0] if rows else None
        else:
            rows = self._rows(self.q_street_members, {"street": self.streets[street].uri})
            res = rows[0] if rows else None
        self._cache[key] = res
        return res

    def municipality_centroid(self, name: str | None) -> tuple[float, float] | None:
        """Mean point of the addresses and POIs of a municipality (``None`` = the whole city), SPARQL AVG."""
        key = ("muni-centroid", name or "")
        if key in self._cache:
            return self._cache[key]
        res = None
        if name:
            rows = list(self.graph.query(self.q_muni_avg, initBindings={"m": MUNI_NS[quote(name, safe="")]}))
        else:
            rows = list(self.graph.query(self.q_city_avg))
        if rows and rows[0]["alat"] is not None and int(rows[0]["n"]) > 0:
            res = (float(rows[0]["alat"]), float(rows[0]["alon"]))
        self._cache[key] = res
        return res

    def same_name_in_settlement(self, row: int) -> int:
        """How many objects carry the same normalised name in the same settlement (1 = unique)."""
        u = self.row_uri[row]
        if u is None:
            return 1
        ident = list(self.graph.query(self.q_name_of, initBindings={"l": u}))
        if not ident:
            return 1
        rows = list(
            self.graph.query(self.q_same_name, initBindings={"nm": ident[0]["nm"], "s": ident[0]["s"]})
        )
        return int(rows[0]["n"]) if rows else 1

    # ------------------------------------------------------------------------------------------
    # Candidate sets: IR scores written into the graph for the length of one SPARQL query
    # ------------------------------------------------------------------------------------------
    @contextmanager
    def _candidate_set(self, targets: Sequence[tuple[URIRef, float]]) -> Iterator[URIRef]:
        """A transient ``gz:candidate`` set in the graph; removed on exit, also when a query fails."""
        self._counter += 1
        q = QUERY_NS[str(self._counter)]
        nodes: list[URIRef] = []
        try:
            for k, (target, weight) in enumerate(targets):
                c = QUERY_NS[f"{self._counter}/{k}"]
                nodes.append(c)
                self.graph.add((q, GZ.candidate, c))
                self.graph.add((c, GZ.target, target))
                self.graph.add((c, GZ.irScore, Literal(float(weight), datatype=XSD.double)))
            yield q
        finally:
            for c in nodes:
                self.graph.remove((c, None, None))
            self.graph.remove((q, None, None))

    def expected_loss_choice(self, rows: Sequence[int], weights: Sequence[float] | None = None) -> int:
        """The row among ``rows`` with the highest weighted expected score against all of them (SPARQL).

        The candidates and their IR scores (``weights``, default 1) are written to the graph as a transient
        ``gz:candidate`` set; one query computes, for every candidate a,
        ``SUM(weight_b * s(geof:distance(a, b)))``
        with the official ``s(d)`` and returns the best (ties: smaller URI). Returns -1 if no candidate has a
        graph node.
        """
        items = [
            (self.row_uri[r], 1.0 if weights is None else float(weights[k]))
            for k, r in enumerate(rows)
            if self.row_uri[r] is not None
        ]
        if not items:
            return -1
        if len(items) == 1:
            return self.uri_to_row[items[0][0]]
        with self._candidate_set(items) as q:
            res = list(self.graph.query(self.q_medoid, initBindings={"q": q}))
        return self.uri_to_row.get(res[0]["a"], -1) if res else -1

    def rank_streets(
        self, streets: Sequence[tuple[int, float]], municipality: str | None, settlement: str | None
    ) -> list[int]:
        """Street entities ordered by place match (municipality + settlement mentioned), IR score, URI."""
        if len(streets) < 2:
            return [j for j, _ in streets]
        qm = MUNI_NS[quote(municipality, safe="")] if municipality else GZ.none
        qs = SETTLE_NS[quote(settlement, safe="")] if settlement else GZ.none
        with self._candidate_set([(self.streets[j].uri, sc) for j, sc in streets]) as q:
            res = list(self.graph.query(self.q_rank_streets, initBindings={"q": q, "qm": qm, "qs": qs}))
        return [self.street_index[r["st"]] for r in res]

    def stats(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "triples": len(self.graph),
            "streets": len(self.streets),
            **{k: round(v, 2) for k, v in self.timings.items()},
        }


__all__ = [
    "GEO",
    "GEOF",
    "GZ",
    "GazetteerKG",
    "Row",
    "StreetInfo",
    "build_graph",
    "geof_distance",
    "register_functions",
    "street_key",
]
