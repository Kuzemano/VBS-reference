"""Builders for the seven query types K1-K7 (Predlog.md 3.2).

Each builder takes a target record, a ``random.Random`` and a :class:`Context`, and returns either a
:class:`Built` (query text plus the list of applied edits) or a :class:`Drop` with a reason. The answer of a
query is always the target record's own coordinates; nothing is invented.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from geoloc.generate import noise
from geoloc.generate.ambiguity import (
    CITY,
    CITY_NAME,
    AmbiguityIndex,
    GeoGrid,
    Scope,
    distance_m,
    norm_street,
    norm_text,
    split_aliases,
)
from geoloc.generate.templates import (
    ALBANIAN_MUNICIPALITY,
    K1_PLACE_WEIGHTS,
    K2_PLACE_WEIGHTS,
    K4_PLACE_WEIGHTS,
    K5_PLACE_WEIGHTS,
    K6_PLACE_WEIGHTS,
    Draft,
    choose_place,
    ends_with_number_token,
    generic_remainder,
    has_type_prefix,
    is_transit,
    latinize,
    sane_housenumber,
    sane_name,
    sane_street,
    weighted_choice,
)
from geoloc.normalize import strip_diacritics

Record = dict[str, Any]

KTYPES: tuple[str, ...] = ("K1", "K2", "K3", "K4", "K5", "K6", "K7")
LANDMARK_RADIUS_M = 150.0
PREPOSITIONS: tuple[str, ...] = ("до", "кај", "спроти", "зад")


@dataclass
class Built:
    text: str
    edits: list[str] = field(default_factory=list)


@dataclass
class Drop:
    reason: str  # "ambiguous" | "no_landmark" | "no_edit" | "typo_collision"


Result = Built | Drop


class Context:
    """Indexes derived from the gazetteer that the builders need (built once)."""

    def __init__(self, records: list[Record]) -> None:
        self.records = records
        self.amb = AmbiguityIndex(records, is_transit=is_transit)
        # named POIs usable as K5 landmarks
        self.landmarks: list[Record] = [
            r for r in records if r["kind"] == "poi" and not is_transit(r) and sane_name(r["names"]["name"])
        ]
        self.landmark_grid = GeoGrid(self.landmarks)
        # (settlement, normalized name) -> number of named POIs INCLUDING bus stops/platforms: the landmark
        # uniqueness rule; street names per settlement and place names (anywhere) also disqualify a landmark.
        self.poi_name_count: Counter[tuple[str, str]] = Counter(
            (r["settlement"], norm_text(r["names"]["name"]))
            for r in records
            if r["kind"] == "poi" and r["names"]["name"]
        )
        self.street_name_keys: set[tuple[str, str]] = {
            (r["settlement"], norm_street(r["names"]["name"])) for r in records if r["kind"] == "street"
        }
        self.place_name_keys: set[str] = {
            norm_text(r["names"]["name"]) for r in records if r["kind"] == "place"
        }
        self._landmark_cache: dict[str, list[Record]] = {}
        self.blocked_landmarks: set[str] = set()  # osm_ids that must not be named as a landmark

    # -- eligibility -----------------------------------------------------------------------------------
    def has_address(self, rec: Record) -> bool:
        """K1-K3 target: address/POI with a sane street and a sane house number."""
        return (
            rec["kind"] in ("address", "poi")
            and sane_street(rec.get("street"))
            and sane_housenumber(rec.get("housenumber"))
        )

    @staticmethod
    def is_numberless(rec: Record) -> bool:
        """Address/POI with a street and no real house number: absent, or the native "бб" / "ББ"."""
        hn = (rec.get("housenumber") or "").strip().lower()
        return hn in ("", "бб", "bb")

    def old_aliases(self, rec: Record) -> list[str]:
        """``old_name`` values (different from the current name) usable for K4 on this record."""
        if rec["kind"] == "street":
            name, muni = rec["names"]["name"], rec["municipality"]
            raw = split_aliases(rec["names"].get("old_name"))
        elif self.has_address(rec):
            name, muni = rec["street"], rec["municipality"]
            raw = self.amb.street_aliases.get((norm_street(name), muni), {}).get("old_name", [])
        else:
            return []
        return [a for a in raw if norm_street(a) != norm_street(name) and sane_street(a)]

    def sq_street_aliases(self, rec: Record) -> list[str]:
        """Albanian street names for an address record (from the matching street record)."""
        if not self.has_address(rec):
            return []
        info = self.amb.street_aliases.get((norm_street(rec["street"]), rec["municipality"]), {})
        return [a for a in info.get("name:sq", []) if sane_street(a)]

    def sq_poi_names(self, rec: Record) -> list[str]:
        if rec["kind"] != "poi" or is_transit(rec):
            return []
        return [a for a in split_aliases(rec["names"].get("name:sq")) if sane_name(a)]

    def landmark_candidates(self, rec: Record) -> list[Record]:
        """Named POIs within 150 m, not the target itself, unique by name in the target's settlement."""
        cached = self._landmark_cache.get(rec["osm_id"])
        if cached is not None:
            return cached
        street_key = norm_street(rec.get("street"))
        out = []
        for poi, _d in self.landmark_grid.within(rec["lat"], rec["lon"], LANDMARK_RADIUS_M):
            if poi["osm_id"] == rec["osm_id"]:
                continue
            key = norm_text(poi["names"]["name"])
            if key == street_key or self.poi_name_count[(rec["settlement"], key)] != 1:
                continue
            if poi["settlement"] != rec["settlement"]:
                continue
            if (poi["settlement"], norm_street(poi["names"]["name"])) in self.street_name_keys:
                continue
            if key in self.place_name_keys:
                continue
            out.append(poi)
        out.sort(key=lambda p: p["osm_id"])
        self._landmark_cache[rec["osm_id"]] = out
        return out

    def eligible_ktypes(self, rec: Record) -> list[str]:
        """K-types this record could be the target of (before the ambiguity filter)."""
        ks: list[str] = []
        if self.has_address(rec):
            ks += ["K1", "K2", "K3"]
        if self.old_aliases(rec):
            ks.append("K4")
        if (
            rec["kind"] in ("address", "poi")
            and sane_street(rec.get("street"))
            and not ends_with_number_token(rec["street"])
            and self.landmark_candidates(rec)
        ):
            ks.append("K5")
        if rec["kind"] == "poi" and not is_transit(rec) and sane_name(rec["names"]["name"]):
            ks.append("K6")
        if self.sq_poi_names(rec) or self.sq_street_aliases(rec):
            ks.append("K7")
        return ks


# -- shared draft helpers ---------------------------------------------------------------------------------


def _address_draft(
    rec: Record, rng: random.Random, words: list[str], weights: dict[str, float], *, full: bool
) -> tuple[Draft, Scope]:
    """Street + number + place draft. ``full`` forces explicit "ул." and "бр." (K2 starts from this)."""
    place, scope = choose_place(rec, rng, weights)
    if has_type_prefix(words):
        ul = None
    elif full:
        ul = "улица" if rng.random() < 0.3 else "ул."
    else:
        ul = weighted_choice(rng, {"ул.": 0.65, "улица": 0.10, "": 0.25}) or None
    roll = rng.random()
    if full:
        br = "број" if roll < 0.25 else "бр."
    else:
        br = "бр." if roll < 0.46 else ("број" if roll < 0.5 else None)
    sep = ", " if rng.random() < 0.85 else " "
    return Draft(
        words=list(words), ul=ul, br=br, number=rec["housenumber"], place=place, place_sep=sep
    ), scope


# -- K1 ----------------------------------------------------------------------------------------------------


def build_k1(rec: Record, rng: random.Random, ctx: Context) -> Result:
    draft, scope = _address_draft(rec, rng, rec["street"].split(), K1_PLACE_WEIGHTS, full=False)
    if ctx.amb.address_ambiguous(rec["street"], rec["housenumber"], scope, rec):
        return Drop("ambiguous")
    return Built(draft.render(), [])


# -- K2 ----------------------------------------------------------------------------------------------------

_K2_OPS = ("drop_place", "drop_ul", "drop_br", "abbr", "trunc", "typo")


def build_k2(rec: Record, rng: random.Random, ctx: Context) -> Result:
    street_words = rec["street"].split()
    offset = 1 if has_type_prefix(street_words) else 0
    draft, scope = _address_draft(rec, rng, street_words, K2_PLACE_WEIGHTS, full=True)
    original_key = norm_street(rec["street"])
    n_ops = 1 if rng.random() < 0.6 else 2
    ops = list(_K2_OPS)
    rng.shuffle(ops)
    partial = False
    core = street_words[offset:]  # clean street words without the type word (what the query intends)
    trunc: tuple[int, str] | None = None  # (index into core, kept prefix)
    # "drop the first word" goes first (the other edits then act on the words that remain)
    remainder = street_words[offset + 1 :]
    if (
        len(remainder) >= 1
        and street_words[offset].isalpha()
        and not generic_remainder(remainder)
        and rng.random() < 0.25
    ):
        draft.edits.append(f"drop:first_word:{street_words[offset]}")
        del draft.words[offset]
        core = remainder
        partial = True
    for op in ops:
        if len(draft.edits) >= n_ops:
            break
        if op == "drop_place" and draft.place:
            draft.edits.append("drop:place")
            draft.place, scope = None, CITY
        elif op == "drop_ul" and draft.ul:
            draft.edits.append("drop:ул.")
            draft.ul = None
        elif op == "drop_br" and draft.br:
            draft.edits.append("drop:бр.")
            draft.br = None
        elif op == "abbr":
            _apply_abbreviation(draft, rng)
        elif op == "trunc" and trunc is None and len(draft.words) - offset >= 2:
            idx = [
                i
                for i in range(offset, len(draft.words))
                if not has_type_prefix([draft.words[i]]) and noise.truncate_word(draft.words[i], rng)
            ]
            if idx:
                i = rng.choice(idx)
                short = noise.truncate_word(draft.words[i], rng)
                if short:
                    draft.edits.append(f"trunc:{draft.words[i]}>{short}")
                    trunc = (i - offset, short[:-1])
                    draft.words[i] = short
        elif op == "typo":
            for _ in range(5):
                words, edits = noise.apply_typos(draft.words, rng, 1 if rng.random() < 0.65 else 2)
                key = norm_street(" ".join(words))
                if edits and (key == original_key or key not in ctx.amb.street_names):
                    draft.words = words
                    draft.edits.extend(edits)
                    break
    if not draft.edits:
        return Drop("no_edit")
    # ambiguity is judged on the intended (clean) description; a dropped first word also matches suffixes
    alias = " ".join(street_words[:offset] + street_words[offset + 1 :]) if partial else rec["street"]
    if ctx.amb.address_ambiguous(alias, rec["housenumber"], scope, rec, partial=partial):
        return Drop("ambiguous")
    if partial or trunc:
        pattern = list(core)
        if trunc:
            pattern[trunc[0]] = trunc[1]
        if ctx.amb.pattern_ambiguous(
            pattern, rec["housenumber"], scope, rec, prefix_idx=trunc[0] if trunc else None, suffix=partial
        ):
            return Drop("ambiguous")
    return Built(draft.render(), draft.edits)


def _apply_abbreviation(draft: Draft, rng: random.Random) -> None:
    """Abbreviate the street-type word, "улица"/"број" or drop a dot ("ул", "бр")."""
    options: list[tuple[str, str]] = []
    for i, w in enumerate(draft.words):
        short = noise.abbreviate_word(w)
        if short and short.lower() != w.lower():
            options.append(("word", str(i)))
    if draft.ul == "улица":
        options.append(("ul", "ул."))
    if draft.ul == "ул.":
        options.append(("ul", "ул"))
    if draft.br == "број":
        options.append(("br", "бр."))
    if draft.br == "бр.":
        options.append(("br", "бр"))
    if not options:
        return
    kind, arg = rng.choice(options)
    if kind == "word":
        i = int(arg)
        short = noise.abbreviate_word(draft.words[i]) or draft.words[i]
        draft.edits.append(f"abbr:{draft.words[i]}>{short}")
        draft.words[i] = short
    elif kind == "ul":
        draft.edits.append(f"abbr:{draft.ul}>{arg}")
        draft.ul = arg
    else:
        draft.edits.append(f"abbr:{draft.br}>{arg}")
        draft.br = arg


# -- K3 ----------------------------------------------------------------------------------------------------

K3_SCHEMES = {"official": 0.40, "plain": 0.40, "mixed": 0.12, "homoglyph": 0.08}


def build_k3(rec: Record, rng: random.Random, ctx: Context) -> Result:
    draft, scope = _address_draft(rec, rng, rec["street"].split(), K1_PLACE_WEIGHTS, full=False)
    if ctx.amb.address_ambiguous(rec["street"], rec["housenumber"], scope, rec):
        return Drop("ambiguous")
    scheme = weighted_choice(rng, K3_SCHEMES)
    text = latinize(draft.render(), rng, scheme)
    edits = [f"translit:{scheme}"]
    if scheme in ("official", "plain") and rng.random() < 0.12:
        text = text.lower()
        edits.append("lowercase")
    return Built(text, edits)


# -- K4 ----------------------------------------------------------------------------------------------------


def build_k4(rec: Record, rng: random.Random, ctx: Context) -> Result:
    aliases = ctx.old_aliases(rec)
    alias = rng.choice(aliases)
    words = alias.split()
    if rec["kind"] == "street":
        place, scope = choose_place(rec, rng, K4_PLACE_WEIGHTS)
        if place is None:
            place, scope = CITY_NAME, CITY
        ul = None if has_type_prefix(words) else "ул."
        draft = Draft(words=words, ul=ul, place=place)
        if ctx.amb.street_ambiguous(alias, scope, rec) or ctx.amb.current_name_conflict(alias, scope, rec):
            return Drop("ambiguous")
        return Built(draft.render(), [f"old_name:{alias}", "street_only"])
    draft, scope = _address_draft(rec, rng, words, K1_PLACE_WEIGHTS, full=False)
    if ctx.amb.address_ambiguous(alias, rec["housenumber"], scope, rec) or ctx.amb.current_name_conflict(
        alias, scope, rec
    ):
        return Drop("ambiguous")
    return Built(draft.render(), [f"old_name:{alias}"])


# -- K5 ----------------------------------------------------------------------------------------------------


def build_k5(rec: Record, rng: random.Random, ctx: Context) -> Result:
    candidates = [p for p in ctx.landmark_candidates(rec) if p["osm_id"] not in ctx.blocked_landmarks]
    if not candidates:
        return Drop("no_landmark")
    rng.shuffle(candidates)
    place, scope = choose_place(rec, rng, K5_PLACE_WEIGHTS)
    words = rec["street"].split()
    for poi in candidates:
        name = poi["names"]["name"]
        # the landmark name must not occur elsewhere (more than 200 m away) inside the mentioned scope ...
        if ctx.amb.name_ambiguous(name, scope, poi, subset=False):
            continue
        # ... and "<street> бб near <landmark>" must not also describe a far-away address on the same street
        if any(
            r["osm_id"] != rec["osm_id"] and scope.contains(r) and distance_m(rec, r) > 200.0
            for r in ctx.amb.same_street_near(rec["street"], poi["lat"], poi["lon"], LANDMARK_RADIUS_M)
        ):
            continue
        prep = rng.choice(PREPOSITIONS)
        ul = None if has_type_prefix(words) else ("ул." if rng.random() < 0.7 else None)
        draft = Draft(words=words, ul=ul, number="бб", landmark=f"{prep} {name}", place=place)
        return Built(draft.render(), [f"landmark:{poi['osm_id']}", f"prep:{prep}"])
    return Drop("ambiguous")


# -- K6 ----------------------------------------------------------------------------------------------------


def build_k6(rec: Record, rng: random.Random, ctx: Context) -> Result:
    place, scope = choose_place(rec, rng, K6_PLACE_WEIGHTS)
    name = rec["names"]["name"]
    if ctx.amb.name_ambiguous(name, scope, rec):
        return Drop("ambiguous")
    sep = ", " if rng.random() < 0.85 else " "
    draft = Draft(words=name.split(), place=place, place_sep=sep)
    return Built(draft.render(), [])


# -- K7 ----------------------------------------------------------------------------------------------------


def _albanian_place(rec: Record, rng: random.Random) -> tuple[str, Scope]:
    muni_sq = ALBANIAN_MUNICIPALITY[rec["municipality"]]
    r = rng.random()
    if r < 0.6:
        return "Shkup", CITY
    if r < 0.8:
        return f"{muni_sq}, Shkup", Scope("municipality", rec["municipality"])
    return muni_sq, Scope("municipality", rec["municipality"])


def build_k7(rec: Record, rng: random.Random, ctx: Context) -> Result:
    place, scope = _albanian_place(rec, rng)
    pois = ctx.sq_poi_names(rec)
    if pois:
        name = rng.choice(pois)
        if ctx.amb.name_ambiguous(name, scope, rec):
            return Drop("ambiguous")
        draft = Draft(words=name.split(), place=place)
        edits = ["sq:poi_name"]
    else:
        alias = rng.choice(ctx.sq_street_aliases(rec))
        words = alias.split()
        if has_type_prefix(words, albanian=True):
            ul = None
        else:
            ul = weighted_choice(rng, {"Rr.": 0.65, "Rruga": 0.25, "Rr": 0.10})
        br = weighted_choice(rng, {"nr.": 0.6, "Nr.": 0.2, "": 0.2}) or None
        if ctx.amb.address_ambiguous(alias, rec["housenumber"], scope, rec):
            return Drop("ambiguous")
        draft = Draft(words=words, ul=ul, br=br, number=rec["housenumber"], place=place)
        edits = ["sq:street_name"]
    text = draft.render()
    if rng.random() < 0.3:
        text = strip_diacritics(text)
        if text != draft.render():
            edits.append("sq:no_diacritics")
    return Built(text, edits)


BUILDERS = {
    "K1": build_k1,
    "K2": build_k2,
    "K3": build_k3,
    "K4": build_k4,
    "K5": build_k5,
    "K6": build_k6,
    "K7": build_k7,
}
