"""Administrative boundaries of the City of Skopje (design: reports/p1_extraction_design.md sections 1-2).

The 11 relation ids are hardcoded and never matched by name. Polygons are assembled by pyosmium's area
assembler (``FileProcessor.with_areas``) and turned into shapely geometries.

Tie rule: a point on a shared border is covered by two polygons; the smallest relation id wins.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import shapely
import shapely.prepared
from shapely import STRtree, wkb
from shapely.geometry.base import BaseGeometry

CITY_REL = 2439740
CITY_NAME = "Град Скопје"
MUNICIPALITY_PREFIX = "Општина "

# relation id -> canonical municipality name (the OSM `name` tag minus "Општина ").
MUNICIPALITY_RELS: dict[int, str] = {
    2432325: "Аеродром",
    2433475: "Бутел",
    2433366: "Гази Баба",
    2440352: "Ѓорче Петров",
    2440380: "Карпош",
    2432321: "Кисела Вода",
    2440308: "Сарај",
    2439777: "Центар",
    2433521: "Чаир",
    2433628: "Шуто Оризари",
}
CANONICAL_MUNICIPALITIES: tuple[str, ...] = tuple(sorted(MUNICIPALITY_RELS.values()))
ALL_BOUNDARY_RELS: tuple[int, ...] = tuple(sorted([CITY_REL, *MUNICIPALITY_RELS]))
assert len(ALL_BOUNDARY_RELS) == 11

# The 54 level-8 settlements inside the city (design section 2). Checked at load time.
EXPECTED_SETTLEMENT_COUNT = 54


class BoundaryError(RuntimeError):
    """The PBF contradicts the accepted boundary design (stop and report, do not improvise)."""


def pick_smallest_id(ids: Iterable[int]) -> int | None:
    """Tie rule: of several covering polygons, return the smallest relation id (``None`` if empty)."""
    best: int | None = None
    for i in ids:
        if best is None or i < best:
            best = i
    return best


class PolygonIndex:
    """Polygons keyed by relation id, with an STRtree for ``covers`` lookups and the tie rule."""

    def __init__(self, polygons: Mapping[int, BaseGeometry]) -> None:
        self._ids: list[int] = sorted(polygons)
        self._geoms: list[BaseGeometry] = [polygons[i] for i in self._ids]
        self._tree = STRtree(self._geoms) if self._geoms else None

    def __len__(self) -> int:
        return len(self._ids)

    def covering_ids(self, lon: float, lat: float) -> list[int]:
        """All relation ids whose polygon covers the point (boundary points count), sorted."""
        if self._tree is None:
            return []
        hits = self._tree.query(shapely.Point(lon, lat), predicate="intersects")
        return sorted(self._ids[int(i)] for i in hits)

    def locate(self, lon: float, lat: float) -> int | None:
        """Relation id of the covering polygon, applying the smallest-id tie rule; ``None`` if none covers."""
        return pick_smallest_id(self.covering_ids(lon, lat))


@dataclass(frozen=True)
class Boundaries:
    """City polygon, 10 municipalities and the level-8 settlements that tile the city."""

    city: BaseGeometry
    municipalities: PolygonIndex
    municipality_names: Mapping[int, str]
    municipality_tags: Mapping[int, Mapping[str, str]]
    settlements: PolygonIndex
    settlement_names: Mapping[int, str]
    municipality_polygons: Mapping[int, BaseGeometry]

    @cached_property
    def city_prepared(self):  # noqa: ANN201 - shapely PreparedGeometry has no public type
        return shapely.prepared.prep(self.city)

    def in_city(self, lon: float, lat: float) -> bool:
        """``covers`` on the city polygon, so border points are inside."""
        return bool(self.city_prepared.covers(shapely.Point(lon, lat)))

    def municipality_of(self, lon: float, lat: float) -> str | None:
        rid = self.municipalities.locate(lon, lat)
        return None if rid is None else self.municipality_names[rid]

    def settlement_of(self, lon: float, lat: float) -> str | None:
        rid = self.settlements.locate(lon, lat)
        return None if rid is None else self.settlement_names[rid]


def canonical_municipality_name(osm_name: str) -> str:
    """``"Општина Аеродром"`` -> ``"Аеродром"``."""
    return osm_name.removeprefix(MUNICIPALITY_PREFIX).strip()


def build_boundaries(
    city: BaseGeometry,
    municipality_tags: Mapping[int, Mapping[str, str]],
    municipality_polygons: Mapping[int, BaseGeometry],
    level8: Mapping[int, tuple[Mapping[str, str], BaseGeometry]],
) -> Boundaries:
    """Assemble :class:`Boundaries` from already loaded polygons (pure, no PBF access).

    ``level8`` holds *all* admin_level=8 polygons that were read; only those whose representative point
    lies in the city are kept as settlements.
    """
    names: dict[int, str] = {}
    for rid, canon in sorted(MUNICIPALITY_RELS.items()):
        if rid not in municipality_polygons or rid not in municipality_tags:
            raise BoundaryError(f"municipality relation {rid} ({canon}) missing from the PBF")
        osm_name = municipality_tags[rid].get("name", "")
        if canonical_municipality_name(osm_name) != canon:
            raise BoundaryError(f"relation {rid}: expected name {canon!r}, found {osm_name!r}")
        names[rid] = canon
    city_prepared = shapely.prepared.prep(city)
    sett_polys: dict[int, BaseGeometry] = {}
    sett_names: dict[int, str] = {}
    for rid in sorted(level8):
        tags, geom = level8[rid]
        if city_prepared.contains(geom.representative_point()):
            sett_polys[rid] = geom
            sett_names[rid] = tags["name"]
    if len(sett_polys) != EXPECTED_SETTLEMENT_COUNT:
        raise BoundaryError(
            f"expected {EXPECTED_SETTLEMENT_COUNT} level-8 settlements in the city, found {len(sett_polys)}"
        )
    return Boundaries(
        city=city,
        municipalities=PolygonIndex({r: municipality_polygons[r] for r in names}),
        municipality_names=names,
        municipality_tags={r: dict(municipality_tags[r]) for r in names},
        settlements=PolygonIndex(sett_polys),
        settlement_names=sett_names,
        municipality_polygons={r: municipality_polygons[r] for r in names},
    )


def load_boundaries(pbf_path: str | Path) -> Boundaries:
    """Read the city, municipality and settlement polygons from the PBF (read-only)."""
    import osmium  # build-time dependency; imported lazily so pure helpers work without it

    factory = osmium.geom.WKBFactory()
    wanted = set(ALL_BOUNDARY_RELS)
    found: dict[int, tuple[dict[str, str], BaseGeometry]] = {}
    level8: dict[int, tuple[dict[str, str], BaseGeometry]] = {}
    processor = (
        osmium.FileProcessor(str(pbf_path))
        .with_areas(osmium.filter.KeyFilter("boundary"))
        .with_filter(osmium.filter.EntityFilter(osmium.osm.AREA))
    )
    for area in processor:
        if area.from_way():
            continue
        tags = dict(area.tags)
        if tags.get("boundary") != "administrative":
            continue
        rid = area.orig_id()
        if rid not in wanted and tags.get("admin_level") != "8":
            continue
        geom = wkb.loads(factory.create_multipolygon(area), hex=True)
        if rid in wanted:
            found[rid] = (tags, geom)
        if tags.get("admin_level") == "8" and "name" in tags:
            level8[rid] = (tags, geom)
    if CITY_REL not in found:
        raise BoundaryError(f"city relation {CITY_REL} missing from the PBF")
    city_tags, city_geom = found[CITY_REL]
    if city_tags.get("name") != CITY_NAME:
        raise BoundaryError(f"relation {CITY_REL}: expected {CITY_NAME!r}, found {city_tags.get('name')!r}")
    return build_boundaries(
        city_geom,
        {r: found[r][0] for r in MUNICIPALITY_RELS if r in found},
        {r: found[r][1] for r in MUNICIPALITY_RELS if r in found},
        level8,
    )
