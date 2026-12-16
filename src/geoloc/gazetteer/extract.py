"""Gazetteer extraction from the OSM PBF (design: reports/p1_extraction_design.md).

Passes (all read-only on the PBF):

1. :func:`geoloc.gazetteer.boundaries.load_boundaries` (areas -> shapely polygons).
2. Relation scan: candidate relations, their members and the municipality ``admin_centre`` nodes.
3. Node + way scan with locations: every candidate object and the geometry needed by the relations.

Each OSM object yields at most one record (precedence ``poi > address > street > place``).
Street ways are merged into one record per ``(name, municipality, settlement)``.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import shapely

from geoloc.gazetteer.boundaries import (
    CITY_REL,
    MUNICIPALITY_RELS,
    Boundaries,
    canonical_municipality_name,
    load_boundaries,
)
from geoloc.io import NAME_KEYS
from geoloc.normalize import fold_homoglyphs

log = logging.getLogger(__name__)

POI_KEYS: tuple[str, ...] = ("amenity", "shop", "office", "tourism", "healthcare", "public_transport")
EXCLUDED_HIGHWAYS: frozenset[str] = frozenset(
    {"proposed", "abandoned", "razed", "disused", "platform", "bus_stop"}
)
TYPE_ORDER: dict[str, int] = {"node": 0, "way": 1, "relation": 2}
_PBF_TYPE = {"n": "node", "w": "way", "r": "relation"}
COORD_DECIMALS = 6

NodeLocs = dict[int, tuple[float, float]]  # node id -> (lon, lat)


# --------------------------------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------------------------------


def unique_node_centroid(nodes: Mapping[int, tuple[float, float]]) -> tuple[float, float] | None:
    """Mean (lon, lat) over **unique node ids** (a closed way's repeated node counts once).

    Summation runs in sorted id order with ``fsum`` so the result never depends on dict order.
    Returns ``None`` for an empty mapping.
    """
    if not nodes:
        return None
    ids = sorted(nodes)
    n = len(ids)
    return (math.fsum(nodes[i][0] for i in ids) / n, math.fsum(nodes[i][1] for i in ids) / n)


def vote(values: Iterable[str | None]) -> str | None:
    """Most common non-null value; ties go to the lexicographically smallest value."""
    counts = Counter(v for v in values if v)
    if not counts:
        return None
    top = max(counts.values())
    return min(v for v, c in counts.items() if c == top)


def merge_street_tags(tag_dicts: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """Merged raw tags of a street group: per key the most common value (ties: smallest), keys sorted."""
    keys = sorted({k for t in tag_dicts for k in t})
    out: dict[str, str] = {}
    for k in keys:
        v = vote(t.get(k) for t in tag_dicts)
        if v is not None:
            out[k] = v
    return out


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def classify(osm_type: str, tags: Mapping[str, str]) -> str | None:
    """Kind of an OSM object (``poi > address > street > place``) or ``None`` if it yields no record."""
    name = _clean(tags.get("name"))
    if name and any(k in tags for k in POI_KEYS):
        return "poi"
    if _clean(tags.get("addr:street")) and _clean(tags.get("addr:housenumber")):
        return "address"
    if (
        osm_type in ("way", "relation")
        and name
        and "highway" in tags
        and tags["highway"].strip() not in EXCLUDED_HIGHWAYS
    ):
        return "street"
    if name and "place" in tags:
        return "place"
    return None


def drop_reason(osm_type: str, tags: Mapping[str, str]) -> str:
    """Why an addr/name/highway candidate that :func:`classify` rejected yields no record."""
    name = _clean(tags.get("name"))
    street = _clean(tags.get("addr:street"))
    number = _clean(tags.get("addr:housenumber"))
    if number and not street:
        return "housenumber_without_street"
    if street and not number:
        return "street_without_housenumber"
    if name and "highway" in tags:
        if osm_type == "node":
            return "named_highway_node"
        return "highway_type_excluded"
    return "other_candidate"


def is_candidate(tags: Mapping[str, str]) -> bool:
    """Cheap pre-filter: could this object become a record or need a drop reason?"""
    if "addr:housenumber" in tags or "addr:street" in tags:
        return True
    return "name" in tags and ("highway" in tags or "place" in tags or any(k in tags for k in POI_KEYS))


def make_names(tags: Mapping[str, str], *, default_name: str | None = None) -> dict[str, str | None]:
    """The ``names`` dict (schema key order). Homoglyph folding applies to all keys except ``name:sq``."""
    names: dict[str, str | None] = {}
    for key in NAME_KEYS:
        raw = _clean(tags.get(key))
        if key == "name" and raw is None:
            raw = default_name
        names[key] = raw if key == "name:sq" else fold_homoglyphs(raw)
    return names


def build_record(
    *,
    osm_id: str,
    kind: str,
    tags: Mapping[str, str],
    lon: float,
    lat: float,
    municipality: str,
    settlement: str,
    street_override: str | None = None,
    members: Sequence[str] | None = None,
    name_overrides: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    """Build one gazetteer record (schema of Predlog 3.1 plus ``tags`` and, for streets, ``members``).

    Derived fields ``names.*`` (except ``name:sq``), ``street`` and ``settlement`` are homoglyph-folded;
    ``tags`` keeps the raw values. House numbers are kept as stripped strings and never folded.
    """
    raw_street = _clean(tags.get("addr:street"))
    housenumber = _clean(tags.get("addr:housenumber"))
    if kind == "street":
        street = fold_homoglyphs(street_override or _clean(tags.get("name")))
        housenumber = None
    elif kind == "place":
        street, housenumber = None, None
    else:
        street = fold_homoglyphs(raw_street)
    default_name = None
    if kind == "address" and street and housenumber:
        default_name = f"{street} {housenumber}"
    names = make_names(tags, default_name=default_name)
    if name_overrides:
        for key, val in name_overrides.items():
            names[key] = val if key == "name:sq" else fold_homoglyphs(val)
    rec: dict[str, Any] = {
        "osm_id": osm_id,
        "kind": kind,
        "names": names,
        "street": street,
        "housenumber": housenumber,
        "postcode": _clean(tags.get("addr:postcode")) if kind in ("address", "poi") else None,
        "settlement": fold_homoglyphs(settlement),
        "municipality": municipality,
        "lat": round(lat, COORD_DECIMALS),
        "lon": round(lon, COORD_DECIMALS),
        "tags": {k: tags[k] for k in sorted(tags)},
    }
    if members is not None:
        rec["members"] = list(members)
    return rec


def osm_sort_key(osm_id: str) -> tuple[int, int]:
    """Sort key ``(type order node<way<relation, numeric id)`` of an ``osm_id`` like ``way/123``."""
    typ, _, num = osm_id.partition("/")
    return (TYPE_ORDER[typ], int(num))


@dataclass
class StreetPiece:
    """One named highway way/relation before street merging."""

    osm_type: str
    osm_id: int
    tags: Mapping[str, str]
    nodes: NodeLocs
    municipality: str
    settlement: str

    @property
    def ref(self) -> str:
        return f"{self.osm_type}/{self.osm_id}"


def merge_street_group(pieces: Sequence[StreetPiece]) -> dict[str, Any]:
    """Merge the pieces of one ``(name, municipality, settlement)`` group into a single street record."""
    pieces = sorted(pieces, key=lambda p: (TYPE_ORDER[p.osm_type], p.osm_id))
    nodes: NodeLocs = {}
    for p in pieces:
        nodes.update(p.nodes)
    centre = unique_node_centroid(nodes)
    if centre is None:
        raise ValueError("street group without geometry")
    ways = [p for p in pieces if p.osm_type == "way"]
    rep = ways[0] if ways else pieces[0]
    tags = merge_street_tags([p.tags for p in pieces])
    name_overrides = {k: vote(p.tags.get(k) for p in pieces) for k in NAME_KEYS}
    return build_record(
        osm_id=rep.ref,
        kind="street",
        tags=tags,
        lon=centre[0],
        lat=centre[1],
        municipality=pieces[0].municipality,
        settlement=pieces[0].settlement,
        members=[p.ref for p in pieces],
        name_overrides=name_overrides,
    )


# --------------------------------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------------------------------


@dataclass
class BuildStats:
    """Extraction-time counters for the audit report (everything counted inside the city unless stated)."""

    candidates_total: int = 0
    outside_city: Counter[str] = field(default_factory=Counter)
    dropped: Counter[str] = field(default_factory=Counter)
    dropped_examples: dict[str, list[str]] = field(default_factory=dict)
    objects_with_housenumber: int = 0
    objects_with_housenumber_and_street: int = 0
    poi_objects: int = 0
    poi_objects_with_street_and_number: int = 0
    highway_way_names: set[str] = field(default_factory=set)
    candidate_relation_types: Counter[str] = field(default_factory=Counter)
    relation_geometry_rule: Counter[str] = field(default_factory=Counter)
    street_pieces: int = 0
    street_groups: int = 0
    # Merged street records whose stored (mean) point falls outside the record's own municipality /
    # settlement (assignment is per member way). Reported, not "fixed": the mean point follows §3.6.
    street_point_other_municipality: list[str] = field(default_factory=list)
    street_point_other_settlement: list[str] = field(default_factory=list)
    municipality_centre_source: dict[str, str] = field(default_factory=dict)

    def drop(self, reason: str, osm_id: str) -> None:
        self.dropped[reason] += 1
        ex = self.dropped_examples.setdefault(reason, [])
        if len(ex) < 5:
            ex.append(osm_id)


# --------------------------------------------------------------------------------------------------
# Extraction
# --------------------------------------------------------------------------------------------------


def relation_node_ids_rule(tags: Mapping[str, str]) -> str:
    """Which relation members supply the geometry: outer ways of a multipolygon, all members otherwise."""
    return "multipolygon_outer" if tags.get("type") == "multipolygon" else "all_members"


def relation_nodes(
    tags: Mapping[str, str],
    members: Sequence[tuple[str, int, str]],
    way_nodes: Mapping[int, NodeLocs],
    node_locs: Mapping[int, tuple[float, float]],
) -> NodeLocs:
    """Node locations of a relation: outer member ways of a multipolygon (design), else every member."""
    nodes: NodeLocs = {}
    multipolygon = relation_node_ids_rule(tags) == "multipolygon_outer"
    for mtype, ref, role in members:
        if mtype == "w" and ref in way_nodes:
            if multipolygon and role not in ("outer", ""):
                continue
            nodes.update(way_nodes[ref])
        elif mtype == "n" and not multipolygon and ref in node_locs:
            nodes[ref] = node_locs[ref]
    return nodes


class _Collector:
    """Classifies candidate objects, assigns municipality/settlement and accumulates records."""

    def __init__(self, bnd: Boundaries, stats: BuildStats) -> None:
        self.bnd = bnd
        self.stats = stats
        self.records: list[dict[str, Any]] = []
        self.street_groups: dict[tuple[str, str, str], list[StreetPiece]] = {}
        self._city = bnd.city_prepared

    def add(self, osm_type: str, osm_id: int, tags: Mapping[str, str], nodes: NodeLocs) -> None:
        stats = self.stats
        ref = f"{osm_type}/{osm_id}"
        stats.candidates_total += 1
        centre = unique_node_centroid(nodes)
        if centre is None:
            stats.drop("no_geometry", ref)
            return
        # Inside-city test and municipality/settlement assignment use the exact (unrounded) centroid; only the
        # stored lat/lon are rounded. Two border ways flip municipality if the rounded point is used instead.
        lon, lat = centre
        kind = classify(osm_type, tags)
        if not self._city.covers(shapely.Point(lon, lat)):
            stats.outside_city[kind or "none"] += 1
            return
        has_number = _clean(tags.get("addr:housenumber")) is not None
        has_street = _clean(tags.get("addr:street")) is not None
        if has_number:
            stats.objects_with_housenumber += 1
            if has_street:
                stats.objects_with_housenumber_and_street += 1
        if kind == "poi":
            stats.poi_objects += 1
            if has_number and has_street:
                stats.poi_objects_with_street_and_number += 1
        if osm_type == "way" and _clean(tags.get("name")) and "highway" in tags:
            stats.highway_way_names.add(tags["name"].strip())
        if kind is None:
            stats.drop(drop_reason(osm_type, tags), ref)
            return
        municipality = self.bnd.municipality_of(lon, lat)
        settlement = self.bnd.settlement_of(lon, lat)
        if municipality is None:
            stats.drop("no_municipality", ref)
            return
        if settlement is None:
            stats.drop("no_settlement", ref)
            return
        if kind == "street":
            # Group on the folded name so homoglyph variants ("Францe" with Latin e) join their street.
            key = (fold_homoglyphs(_clean(tags["name"])), municipality, settlement)
            self.street_groups.setdefault(key, []).append(
                StreetPiece(osm_type, osm_id, dict(tags), dict(nodes), municipality, settlement)
            )
            stats.street_pieces += 1
            return
        self.records.append(
            build_record(
                osm_id=ref,
                kind=kind,
                tags=tags,
                lon=lon,
                lat=lat,
                municipality=municipality,
                settlement=settlement,
            )
        )

    def finish_streets(self) -> None:
        for key in sorted(self.street_groups):
            rec = merge_street_group(self.street_groups[key])
            if self.bnd.municipality_of(rec["lon"], rec["lat"]) != rec["municipality"]:
                self.stats.street_point_other_municipality.append(rec["osm_id"])
            if self.bnd.settlement_of(rec["lon"], rec["lat"]) != rec["settlement"]:
                self.stats.street_point_other_settlement.append(rec["osm_id"])
            self.records.append(rec)
        self.stats.street_groups = len(self.street_groups)


def _scan_relations(
    osmium_mod: Any, pbf: str
) -> tuple[dict[int, tuple[dict[str, str], list]], dict[int, int]]:
    """Candidate relations (non-administrative) with members, and municipality admin_centre node ids."""
    candidates: dict[int, tuple[dict[str, str], list[tuple[str, int, str]]]] = {}
    admin_centres: dict[int, int] = {}
    for rel in osmium_mod.FileProcessor(pbf, osmium_mod.osm.RELATION):
        tags = dict(rel.tags)
        if rel.id in MUNICIPALITY_RELS:
            for m in rel.members:
                if m.type == "n" and m.role == "admin_centre":
                    admin_centres[rel.id] = m.ref
            continue
        if tags.get("boundary") == "administrative" or not is_candidate(tags):
            continue
        candidates[rel.id] = (tags, [(m.type, m.ref, m.role) for m in rel.members])
    return candidates, admin_centres


def _municipality_records(
    bnd: Boundaries,
    admin_centres: Mapping[int, int],
    node_locs: Mapping[int, tuple[float, float]],
    stats: BuildStats,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rid in sorted(MUNICIPALITY_RELS):
        canon = bnd.municipality_names[rid]
        tags = dict(bnd.municipality_tags[rid])
        ac = admin_centres.get(rid)
        if ac is not None and ac in node_locs:
            lon, lat = node_locs[ac]
            stats.municipality_centre_source[canon] = f"admin_centre node/{ac}"
        else:
            c = bnd.municipality_polygons[rid].centroid
            lon, lat = c.x, c.y
            stats.municipality_centre_source[canon] = "polygon centroid"
        settlement = bnd.settlement_of(lon, lat)
        if settlement is None:
            raise RuntimeError(f"municipality {canon}: centre point is in no settlement")
        assert canonical_municipality_name(tags["name"]) == canon
        out.append(
            build_record(
                osm_id=f"relation/{rid}",
                kind="place",
                tags=tags,
                lon=lon,
                lat=lat,
                municipality=canon,
                settlement=settlement,
                name_overrides={"name": canon},
            )
        )
    return out


def build_gazetteer_with_stats(pbf_path: str | Path) -> tuple[list[dict[str, Any]], BuildStats]:
    """Build the gazetteer and the extraction statistics from the PBF (read-only, deterministic)."""
    import osmium  # build-time dependency

    pbf = str(pbf_path)
    stats = BuildStats()
    bnd = load_boundaries(pbf)
    rel_candidates, admin_centres = _scan_relations(osmium, pbf)
    need_ways = {ref for _, members in rel_candidates.values() for t, ref, _ in members if t == "w"}
    need_nodes = {ref for _, members in rel_candidates.values() for t, ref, _ in members if t == "n"}
    need_nodes |= set(admin_centres.values())

    collector = _Collector(bnd, stats)
    way_nodes: dict[int, NodeLocs] = {}
    node_locs: dict[int, tuple[float, float]] = {}
    processor = osmium.FileProcessor(pbf, osmium.osm.NODE | osmium.osm.WAY).with_locations()
    for obj in processor:
        if obj.is_node():
            if not obj.location.valid():
                continue
            loc = (obj.location.lon, obj.location.lat)
            if obj.id in need_nodes:
                node_locs[obj.id] = loc
            tags = {t.k: t.v for t in obj.tags}
            if tags and is_candidate(tags):
                collector.add("node", obj.id, tags, {obj.id: loc})
        else:
            tags = {t.k: t.v for t in obj.tags}
            cand = bool(tags) and is_candidate(tags)
            if not cand and obj.id not in need_ways:
                continue
            nodes: NodeLocs = {n.ref: (n.lon, n.lat) for n in obj.nodes if n.location.valid()}
            if obj.id in need_ways:
                way_nodes[obj.id] = nodes
            if cand:
                collector.add("way", obj.id, tags, nodes)

    for rid in sorted(rel_candidates):
        tags, members = rel_candidates[rid]
        stats.candidate_relation_types[tags.get("type", "<none>")] += 1
        stats.relation_geometry_rule[relation_node_ids_rule(tags)] += 1
        collector.add("relation", rid, tags, relation_nodes(tags, members, way_nodes, node_locs))

    collector.finish_streets()
    records = collector.records + _municipality_records(bnd, admin_centres, node_locs, stats)
    records.sort(key=lambda r: osm_sort_key(r["osm_id"]))
    ids = [r["osm_id"] for r in records]
    if len(ids) != len(set(ids)):
        dup = sorted(i for i, c in Counter(ids).items() if c > 1)
        raise RuntimeError(f"duplicate osm_id in gazetteer: {dup[:5]}")
    log.info("built %d records (city relation %d)", len(records), CITY_REL)
    return records, stats


def build_gazetteer(pbf_path: str | Path) -> list[dict[str, Any]]:
    """Build the canonical gazetteer from the PBF: sorted ``(type, id)``, deterministic."""
    return build_gazetteer_with_stats(pbf_path)[0]
