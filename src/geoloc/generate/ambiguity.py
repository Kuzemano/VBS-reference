"""Ambiguity filter (Predlog.md 3.2 rule 3) and the spatial helpers used by the K5 landmark rule.

A query is ambiguous when another gazetteer record, more than ``AMBIGUITY_M`` metres from the target, matches
the same *description*. Descriptions are compared on normalized text (``norm_text``): homoglyphs folded,
lower-cased, plain-Latin transliteration, punctuation stripped. Aliases of a street (``old_name``,
``name:sq``)
are looked up through the street records, so "ул. <old name> 5" also collides with a record whose current
street name equals that old name.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from geoloc.geo import haversine_m
from geoloc.normalize import fold_homoglyphs, to_latin_plain

AMBIGUITY_M = 200.0
CITY_NAME = "Скопје"

# Leading street-type tokens (already in plain-Latin form) that are ignored when comparing street names.
_TYPE_TOKENS = frozenset(
    {"ul", "ulica", "bul", "bulevar", "blvd", "bulevardi", "rr", "rruga", "str", "ulicha"}
)
# Tokens ignored when two POI/street names are compared as token sets (type words, "no.", municipality word).
_NAME_STOP = frozenset(
    {
        "ul",
        "ulica",
        "bul",
        "bulevar",
        "br",
        "broj",
        "rr",
        "rruga",
        "nr",
        "blvd",
        "bulevardi",
        "opstina",
        "komuna",
    }
)
# Words of the canonical text used to de-duplicate queries (type words, number words, the city).
_CANON_STOP = frozenset(
    {"ul", "ulica", "bul", "bulevar", "br", "broj", "skopje", "1000", "opstina", "rr", "rruga", "nr", "shkup"}
)
_NON_ALNUM = re.compile(r"[^0-9a-z]+")
# Latin digraphs collapsed so that official-Latin, plain-Latin and Cyrillic input give the same key.
_DIGRAPHS = (("dzh", "dz"), ("zh", "z"), ("sh", "s"), ("ch", "c"), ("kj", "k"), ("gj", "g"))

Record = dict[str, Any]


def norm_text(text: str | None) -> str:
    """Matching key: fold homoglyphs, lower-case, plain-Latin, punctuation collapsed to single spaces."""
    if not text:
        return ""
    folded = fold_homoglyphs(text) or ""
    latin = (to_latin_plain(folded.lower()) or "").lower()
    for long, short in _DIGRAPHS:
        latin = latin.replace(long, short)
    return _NON_ALNUM.sub(" ", latin).strip()


def name_tokens(text: str | None) -> tuple[str, ...]:
    """Ordered tokens of ``norm_text`` without type/number words (used for name subset/equality tests)."""
    return tuple(t for t in norm_text(text).split() if t not in _NAME_STOP)


def canonical_text(text: str | None) -> str:
    """De-duplication key of a query: normalized tokens without type words, number words and the city name."""
    return " ".join(t for t in norm_text(text).split() if t not in _CANON_STOP)


def norm_street(text: str | None) -> str:
    """:func:`norm_text` with a leading street-type token (ул., бул., Rr., ...) removed."""
    tokens = norm_text(text).split()
    while tokens and tokens[0] in _TYPE_TOKENS and len(tokens) > 1:
        tokens = tokens[1:]
    return " ".join(tokens)


def norm_hn(text: str | None) -> str:
    """House-number key: lower-case, Cyrillic letters to Latin, no spaces ("15 А" -> "15a").

    "/" and "-" stay as separators, so "15/2" and "152" are different keys.
    """
    if not text:
        return ""
    return "".join(
        part if part in ("/", "-") else norm_text(part).replace(" ", "")
        for part in re.split(r"([/\-])", text)
    )


def split_aliases(value: str | None) -> list[str]:
    """Split an ``old_name`` / ``name:sq`` value on ';' into stripped non-empty names."""
    if not value:
        return []
    return [p.strip() for p in value.split(";") if p.strip()]


@dataclass(frozen=True)
class Scope:
    """The place a query mentions: the whole city, one municipality or one settlement."""

    kind: str  # "city" | "municipality" | "settlement"
    value: str | None = None

    def contains(self, rec: Record) -> bool:
        if self.kind == "municipality":
            return rec.get("municipality") == self.value
        if self.kind == "settlement":
            return rec.get("settlement") == self.value
        return True


CITY = Scope("city")


def distance_m(a: Record, b: Record) -> float:
    return haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])


class GeoGrid:
    """Fixed-size lat/lon grid for radius queries (cells are larger than any radius we ask for)."""

    CELL_DEG = 0.004  # about 440 m of latitude and 330 m of longitude at 42 N

    def __init__(self, records: Iterable[Record]) -> None:
        self._cells: dict[tuple[int, int], list[Record]] = defaultdict(list)
        for rec in records:
            self._cells[self._cell(rec["lat"], rec["lon"])].append(rec)

    @classmethod
    def _cell(cls, lat: float, lon: float) -> tuple[int, int]:
        return math.floor(lat / cls.CELL_DEG), math.floor(lon / cls.CELL_DEG)

    def within(self, lat: float, lon: float, radius_m: float) -> Iterator[tuple[Record, float]]:
        """Yield ``(record, distance_m)`` for records within ``radius_m`` (radius must be <= 300 m)."""
        if radius_m > 300:
            raise ValueError("radius too large for the grid cell size")
        ci, cj = self._cell(lat, lon)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for rec in self._cells.get((ci + di, cj + dj), ()):
                    d = haversine_m(lat, lon, rec["lat"], rec["lon"])
                    if d <= radius_m:
                        yield rec, d


class AmbiguityIndex:
    """Lookup structures over the whole gazetteer (all splits: ambiguity is about the map, not the split)."""

    def __init__(self, records: list[Record], *, is_transit: Any = None) -> None:
        self._is_transit = is_transit or (lambda r: False)
        # (norm street, municipality) -> aliases (old_name / name:sq values) of the street record(s)
        self.street_aliases: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(
            lambda: {"old_name": [], "name:sq": []}
        )
        streets = [r for r in records if r["kind"] == "street"]
        for r in streets:
            key = (norm_street(r["names"]["name"]), r["municipality"])
            for field in ("old_name", "name:sq"):
                for alias in split_aliases(r["names"].get(field)):
                    if alias not in self.street_aliases[key][field]:
                        self.street_aliases[key][field].append(alias)

        # (alias, house number) -> records (kind address/poi with street + housenumber)
        self._addr: dict[tuple[str, str], list[Record]] = defaultdict(list)
        # same, keyed by the alias without its first word (K2 "dropped first word" queries)
        self._addr_suffix: dict[tuple[str, str], list[Record]] = defaultdict(list)
        for r in records:
            if r["kind"] not in ("address", "poi") or not r.get("street") or not r.get("housenumber"):
                continue
            hn = norm_hn(r["housenumber"])
            for alias in self.aliases_of_street(r["street"], r["municipality"]):
                key_alias = norm_street(alias)
                self._addr[(key_alias, hn)].append(r)
                words = key_alias.split()
                if len(words) >= 2:
                    self._addr_suffix[(" ".join(words[1:]), hn)].append(r)

        # all address/POI records by house number (for the K2 truncation / dropped-word pattern check)
        self._by_hn: dict[str, list[Record]] = defaultdict(list)
        for r in records:
            if r["kind"] in ("address", "poi") and r.get("street") and r.get("housenumber"):
                self._by_hn[norm_hn(r["housenumber"])].append(r)

        # Named non-address records (POI incl. transit stops, streets, places) by name token: an entry is
        # (record, tokens in order, token set). Names considered: ``name`` and every ``name:sq`` alias.
        self._name_entries: dict[str, list[tuple[Record, tuple[str, ...], frozenset[str]]]] = defaultdict(
            list
        )
        for r in records:
            if r["kind"] not in ("poi", "street", "place"):
                continue
            for name in [r["names"].get("name"), *split_aliases(r["names"].get("name:sq"))]:
                toks = name_tokens(name)
                if toks:
                    entry = (r, toks, frozenset(toks))
                    for tok in sorted(set(toks)):
                        self._name_entries[tok].append(entry)

        # current-name index: street name (normalized) -> street and address/POI records on that street
        self._current: dict[str, list[Record]] = defaultdict(list)
        for r in records:
            if r["kind"] == "street":
                self._current[norm_street(r["names"]["name"])].append(r)
            elif r["kind"] in ("address", "poi") and r.get("street"):
                self._current[norm_street(r["street"])].append(r)

        # alias -> street records (name, old_name, name:sq)
        self._street: dict[str, list[Record]] = defaultdict(list)
        self.street_names: set[str] = set()
        for r in streets:
            names = [r["names"]["name"], *split_aliases(r["names"].get("old_name"))]
            names += split_aliases(r["names"].get("name:sq"))
            for name in names:
                if name:
                    self._street[norm_street(name)].append(r)
                    self.street_names.add(norm_street(name))
        # every street-ish name seen on address/poi records, for the typo-collision check
        for r in records:
            if r["kind"] in ("address", "poi") and r.get("street"):
                self.street_names.add(norm_street(r["street"]))

        # records that carry a street name: for the "same street within 150 m of the landmark" check (K5)
        self._street_grid = GeoGrid(r for r in records if r["kind"] in ("address", "poi") and r.get("street"))

    # -- aliases ---------------------------------------------------------------------------------------
    def aliases_of_street(self, street: str, municipality: str) -> list[str]:
        """The street name plus its ``old_name`` / ``name:sq`` aliases from the matching street records."""
        out = [street]
        info = self.street_aliases.get((norm_street(street), municipality))
        if info:
            out += info["old_name"] + info["name:sq"]
        return out

    # -- queries ---------------------------------------------------------------------------------------
    def address_ambiguous(
        self, alias: str, housenumber: str, scope: Scope, target: Record, *, partial: bool = False
    ) -> bool:
        """True if another address/POI more than 200 m away matches (alias, house number) inside ``scope``.

        ``partial=True`` additionally matches records whose street name *without its first word* equals
        ``alias`` (for queries that dropped the first word of the street name).
        """
        key = (norm_street(alias), norm_hn(housenumber))
        pools = [self._addr.get(key, ())]
        if partial:
            pools.append(self._addr_suffix.get(key, ()))
        return any(
            r["osm_id"] != target["osm_id"] and scope.contains(r) and distance_m(target, r) > AMBIGUITY_M
            for pool in pools
            for r in pool
        )

    def name_ambiguous(self, name: str, scope: Scope, target: Record, *, subset: bool = True) -> bool:
        """True if another named POI / street / place more than 200 m away in ``scope`` has a matching name.

        Matching is on normalized token sequences without type words. With ``subset=True`` (K6/K7) the query
        name is also ambiguous when its tokens are a subset of another record's name tokens ("Royal" versus
        "Royal Burger"); with ``subset=False`` (K5 landmarks) only an equal name counts. Bus stops, streets
        and places are included, and ``name:sq`` aliases are compared too.
        """
        q = name_tokens(name)
        if not q:
            return True  # a name made only of type words cannot identify anything
        qset = frozenset(q)
        rarest = min(qset, key=lambda t: len(self._name_entries.get(t, ())))
        for r, toks, tset in self._name_entries.get(rarest, ()):
            if r["osm_id"] == target["osm_id"] or not scope.contains(r):
                continue
            if (qset <= tset if subset else toks == q) and distance_m(target, r) > AMBIGUITY_M:
                return True
        return False

    def current_name_conflict(self, alias: str, scope: Scope, target: Record) -> bool:
        """True if ``alias`` is also a CURRENT street name and any street/address/POI on a street with
        that name inside ``scope`` is more than 200 m from the target (K4: an old name in use today)."""
        return any(
            r["osm_id"] != target["osm_id"] and scope.contains(r) and distance_m(target, r) > AMBIGUITY_M
            for r in self._current.get(norm_street(alias), ())
        )

    def pattern_ambiguous(
        self,
        words: list[str],
        housenumber: str,
        scope: Scope,
        target: Record,
        *,
        prefix_idx: int | None = None,
        suffix: bool = False,
    ) -> bool:
        """K2 shortened streets: another street with the same house number whose (type-stripped) words match.

        ``words`` are the intended street words; the word at ``prefix_idx`` matches any word that starts
        with it (a truncation); with ``suffix=True`` the pattern may match the LAST words of a longer street
        name (a dropped first word). Only records more than 200 m away in ``scope`` and with a different
        street name than the target count.
        """
        pat = [norm_text(w) for w in words]
        own = norm_street(target.get("street"))
        for r in self._by_hn.get(norm_hn(housenumber), ()):
            if r["osm_id"] == target["osm_id"] or not scope.contains(r) or norm_street(r["street"]) == own:
                continue
            rw = norm_street(r["street"]).split()
            if len(rw) < len(pat) or (not suffix and len(rw) != len(pat)):
                continue
            seg = rw[len(rw) - len(pat) :]
            matches = all(
                w.startswith(p) if i == prefix_idx else w == p
                for i, (p, w) in enumerate(zip(pat, seg, strict=True))
            )
            if matches and distance_m(target, r) > AMBIGUITY_M:
                return True
        return False

    def street_ambiguous(self, alias: str, scope: Scope, target: Record) -> bool:
        """True if another street record with this name/alias in ``scope`` is more than 200 m from target."""
        return any(
            r["osm_id"] != target["osm_id"] and scope.contains(r) and distance_m(target, r) > AMBIGUITY_M
            for r in self._street.get(norm_street(alias), ())
        )

    def same_street_near(self, street: str, lat: float, lon: float, radius_m: float) -> Iterator[Record]:
        """Address/POI records on ``street`` (normalized) within ``radius_m`` of a point."""
        key = norm_street(street)
        for r, _d in self._street_grid.within(lat, lon, radius_m):
            if norm_street(r["street"]) == key:
                yield r
