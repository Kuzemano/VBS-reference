"""Hybrid resolver (P5, milestone M3): **IR + Knowledge Graph** (Predlog.md section 4.2).

Only used by ``--mode hybrid``; ``--mode pure`` never imports this module, so the Pure-IR submission stays
bit-identical. The two declared technologies split the work, and every step that ranks or selects candidates
is IR or KG/SPARQL:

IR   (``geoloc.retrieval.pure``)  proposes and ranks candidates: the full query, the street part and the
                                  landmark phrase are searched separately; every score used is an IR score.
KG   (``geoloc.kg``, rdflib)      resolves structure and space by SPARQL over the gazetteer graph: objects on
                                  a street with a given number, the nearest lower/higher number of the same
                                  parity, objects within a radius of a landmark (``geof:distance``), the place
                                  hierarchy, the expected-loss choice among near-tied candidates, the order of
                                  same-named streets, aggregates for the fallback chain.

Python helpers that neither rank nor select: the rule-based parser (``geoloc.parse``), fixed-table
transliteration (``geoloc.normalize``) and interpolation arithmetic (``geoloc.geo.resolve_number``). The few
decision rules that fuse IR scores with a KG flag are declared in ``reports/p5_hybrid_design.md`` (the street
margin, the place margin, the landmark pair score, the "whole query is one POI name" test).

Routes (``Resolution.route``):

``address``   the query has a house number. The street is resolved first: a street whose normalised name (or
              alias: old name, Albanian name) equals the parsed street name beats any fuzzy match; otherwise
              the street of the IR top-1 record is used. SPARQL then returns the objects on that street with
              the exact number (any suffix when the suffix does not match); if there are none, the nearest
              lower and higher number of the same parity, which are interpolated. It never jumps to another
              street because it has the exact number; a street without any numbered record gets the
              street-level point (fallback chain below).
``landmark``  no number, a street part and a landmark phrase (до/кај/спроти/зад ...): the IR-ranked landmark
              candidates and street candidates are tried in IR order; the first pair for which SPARQL finds
              objects of the street within ``landmark_radius_m`` of the landmark wins (the SPARQL
              expected-loss choice among those objects; the landmark itself when no pair works). A query that
              is one POI name containing a preposition ("Кај Џино", "Жичница до Милениумски крст") is not a
              landmark query: the IR top-1 record's name covers the whole query and there is no ``бб`` or
              street-type word.
``general``   everything else: the IR top-1, soft place boost from the KG hierarchy, SPARQL expected-loss
              choice among near-ties.
fallbacks     street point nearest to the centroid of the street's records (SPARQL AVG), then the centroid of
              the mentioned municipality, then the city centre. Any failure of a route falls back to the next
              one and finally to the plain IR top-1 (see ``geoloc.predict``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from geoloc.geo import HouseNumber, Numbered, parse_housenumber, resolve_number
from geoloc.kg import TYPE_WORDS, GazetteerKG, Row
from geoloc.normalize import analyze, ascii_fold
from geoloc.parse import CITY_WORDS, LANDMARK_PREPS, PlaceTable, parse_query, ul_digit_rewrite
from geoloc.retrieval.pure import PureRetriever, top_k_indices

log = logging.getLogger(__name__)

_CHUNK = 64
_PREP_WORDS = frozenset(p[0] for p in LANDMARK_PREPS if len(p) == 1)
CITY_TOKENS = frozenset(analyze(w)[0] for w in CITY_WORDS if analyze(w))
COORD_DECIMALS = 7  # interpolated and averaged points are written with 7 decimals (about 1 cm)
MAX_TIED = 30  # candidates in one SPARQL expected-loss choice (its cost grows with the square)
MAX_EXACT_STREETS = 200  # same-named streets (village "Улица 4" exists in dozens of settlements)
_TYPE_WORD = re.compile(r"(?<!\w)(?:ул|улица|ul|ulica|rr|rruga)(?!\w)")


@dataclass(frozen=True)
class HybridConfig:
    """Tunable constants. Defaults are the values chosen on train (``reports/p5_tuning.md``)."""

    max_streets: int = 6  # IR street candidates tried per query
    tie_eps: float = 0.05  # near-tied: fused score >= (1 - eps) * top
    tie_gap: float = 0.02  # ... and the chain of near-tied scores breaks at the first drop larger than this
    place_margin: float = 0.3  # a place record beaten by a non-place candidate within this margin loses
    place_queries: bool = True  # a query that is only a municipality / settlement name gets its place record
    place_boost_muni: float = 0.0  # soft boost for the mentioned municipality (KG hierarchy)
    place_boost_settlement: float = 0.0
    landmark_radius_m: float = (
        175.0  # train optimum 150 m (the generator's rule); 175 costs 0.002 and is more robust
    )
    landmark_candidates: int = 5
    landmark_policy: str = "medoid"  # medoid | nearest | landmark
    street_level: str = "centroid"  # a street without usable number: centroid | none
    use_address_route: bool = True
    use_landmark_route: bool = True
    use_ties: bool = True
    street_margin: float = 0.45  # IR top-1's street may trail the best street-only match by this much
    exact_name_streets: bool = True  # a street named exactly like the query beats fuzzy matches


@dataclass(frozen=True)
class Resolution:
    lat: float
    lon: float
    osm_id: str | None
    route: str
    detail: str = ""

    def as_record(self) -> dict[str, Any]:
        return {"lat": self.lat, "lon": self.lon, "osm_id": self.osm_id}


class HybridResolver:
    """Build once from the gazetteer records, a :class:`PureRetriever` and a :class:`GazetteerKG`."""

    def __init__(
        self,
        records: Sequence[dict[str, Any]],
        retriever: PureRetriever,
        kg: GazetteerKG,
        config: HybridConfig | None = None,
        centre: tuple[float, float] | None = None,
    ) -> None:
        self.records = records
        self.pr = retriever
        self.kg = kg
        self.cfg = config or HybridConfig()
        n = len(records)
        self.n = n
        self.lat = np.array([r["lat"] for r in records], dtype=np.float64)
        self.lon = np.array([r["lon"] for r in records], dtype=np.float64)
        lat0 = 42.0
        self.xy = np.column_stack(
            [(self.lon - 21.43) * 111194.9266 * np.cos(np.radians(lat0)), (self.lat - lat0) * 111194.9266]
        )
        self.kind = [r.get("kind") for r in records]
        self.is_segment = np.array([k == "street" for k in self.kind], dtype=bool)
        self.is_place = np.array([k == "place" for k in self.kind], dtype=bool)
        # the record's own name contains a landmark preposition ("Кај Џино"): the analyzer drops such words
        self.name_has_prep = np.array([self._name_has_prep(r) for r in records], dtype=bool)
        self.has_name = np.array([bool(t) for t in self.pr.documents.fields["name"]], dtype=bool)
        self.muni_arr = np.array(kg.muni_of_row, dtype=object)
        self.settle_arr = np.array(kg.settle_of_row, dtype=object)
        self.places = PlaceTable.from_records(records)
        self.centre = centre or (
            float(np.median(self.lat)) if n else 42.0,
            float(np.median(self.lon)) if n else 21.43,
        )
        # the street of every row (onStreet for addresses/POIs, segmentOf for street ways), from the KG
        self.row_street = np.array(
            [kg.street_of[i] if kg.street_of[i] >= 0 else kg.segment_of[i] for i in range(n)], dtype=np.int64
        )
        order: list[int] = []
        ptr: list[int] = []
        for st in kg.streets:
            ptr.append(len(order))
            order.extend(st.members or [0])
        self._mem_idx = np.array(order, dtype=np.int64)
        self._mem_ptr = np.array(ptr, dtype=np.int64)
        self._empty_streets = np.array([not st.members for st in kg.streets], dtype=bool)
        self._choice_cache: dict[Any, int] = {}

    @classmethod
    def build(
        cls,
        records: Sequence[dict[str, Any]],
        *,
        retriever: PureRetriever | None = None,
        kg: GazetteerKG | None = None,
        config: HybridConfig | None = None,
        centre: tuple[float, float] | None = None,
        variant: str = "D",
    ) -> HybridResolver:
        pr = retriever if retriever is not None else PureRetriever.build(records, variant=variant)
        return cls(records, pr, kg if kg is not None else GazetteerKG.build(records), config, centre)

    def with_config(self, **kw: Any) -> HybridResolver:
        """A resolver sharing the (expensive) index but with changed constants (tuning sweeps)."""
        clone = object.__new__(HybridResolver)
        clone.__dict__.update(self.__dict__)
        clone.cfg = replace(self.cfg, **kw)
        return clone

    # ------------------------------------------------------------------------------------------
    # IR access
    # ------------------------------------------------------------------------------------------
    def _glued_word_in_index(self, text: str) -> bool:
        """A letter+digit token of the query ("Кордис1") that is itself a term of the IR index."""
        vocab = self.pr.bm25.vocab
        return any(t in vocab and t.isalnum() and not t.isalpha() and not t.isdigit() for t in analyze(text))

    def _fused(self, texts: Sequence[str]) -> np.ndarray:
        """Fused IR scores ``(len(texts), n)``, each row divided by its maximum (0 where nothing matches)."""
        bm, ng = self.pr.component_scores(list(texts))
        f = self.pr.fuse(bm, ng)
        mx = f.max(axis=1, keepdims=True) if f.shape[1] else np.zeros((f.shape[0], 1))
        return np.divide(f, mx, out=np.zeros_like(f), where=mx > 0)

    def _street_scores(self, g: np.ndarray) -> np.ndarray:
        """IR score of every street entity: the best score among the records the KG links to it."""
        if not len(self._mem_idx):
            return np.zeros(0)
        s = np.maximum.reduceat(g[self._mem_idx], self._mem_ptr)
        s[self._empty_streets] = 0.0
        return s

    # ------------------------------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------------------------------
    def _choose(self, rows: Sequence[int], weights: Sequence[float] | None = None) -> int:
        """Expected-loss choice among candidate rows, by SPARQL (``GazetteerKG.expected_loss_choice``)."""
        rows = list(rows)
        w = None if weights is None else [float(x) for x in weights]
        if len(rows) > MAX_TIED:  # a systematic sample in the given (IR / distance) order, not the first few
            keep = np.unique(np.linspace(0, len(rows) - 1, MAX_TIED).round().astype(int))
            rows = [rows[i] for i in keep]
            w = None if w is None else [w[i] for i in keep]
        key = (tuple(rows), None if w is None else tuple(round(x, 6) for x in w))
        if key not in self._choice_cache:
            pick = self.kg.expected_loss_choice(rows, w)
            self._choice_cache[key] = pick if pick >= 0 else int(rows[0])
        return self._choice_cache[key]

    def _res(self, i: int, route: str, detail: str = "") -> Resolution:
        oid = self.records[i].get("osm_id")
        return Resolution(
            float(self.lat[i]), float(self.lon[i]), oid if isinstance(oid, str) else None, route, detail
        )

    def _row_res(self, r: Row, route: str, detail: str) -> Resolution:
        if r.row >= 0:
            return self._res(r.row, route, detail)
        return Resolution(round(r.lat, COORD_DECIMALS), round(r.lon, COORD_DECIMALS), None, route, detail)

    def _fallback(self, municipality: str | None) -> Resolution:
        """Municipality centroid (SPARQL AVG), then the city centre."""
        c = self.kg.municipality_centroid(municipality) if municipality else None
        if c is not None:
            return Resolution(
                round(c[0], COORD_DECIMALS),
                round(c[1], COORD_DECIMALS),
                None,
                "fallback",
                "municipality-centroid",
            )
        c = self.kg.municipality_centroid(None) or self.centre
        return Resolution(
            round(c[0], COORD_DECIMALS), round(c[1], COORD_DECIMALS), None, "fallback", "city-centre"
        )

    def _street_level(self, street: int, route: str) -> Resolution | None:
        """A street without a usable number: its point nearest to the centroid of its records (SPARQL)."""
        if self.cfg.street_level != "centroid":
            return None
        r = self.kg.street_nearest_to_centroid(street)
        return self._row_res(r, route, "street-centroid") if r is not None else None

    def _boost(self, f: np.ndarray, p) -> np.ndarray:
        """Soft place boost from the KG hierarchy (inMunicipality / inSettlement). Never a filter."""
        c = self.cfg
        if (c.place_boost_muni <= 0 and c.place_boost_settlement <= 0) or not (
            p.municipality or p.settlement
        ):
            return f
        out = f.copy()
        pos = out > 0
        if p.municipality and c.place_boost_muni > 0:
            out[pos & (self.muni_arr == p.municipality)] += c.place_boost_muni
        if p.settlement and c.place_boost_settlement > 0:
            out[pos & (self.settle_arr == p.settlement)] += c.place_boost_settlement
        return out

    def _exact_streets(self, p, gs: np.ndarray, numbers: Sequence[int] = ()) -> list[int]:
        """Street entities whose normalised name or alias equals the parsed street name (IR score order).

        Two readings of the query are tried, the first with a hit wins: the street text with the place words
        left in (a street can be called "Гази Баба" or "Македонија"), then with municipality and settlement
        mentions removed. ``numbers`` are numbers that may belong to the street's own name (``Улица 14``); a
        query that names nothing but a street-type word and a number ("ул. 14, Драчево") matches ``Улица 14``
        only then. Streets in the mentioned municipality or settlement come first (a soft preference: the
        mention may be wrong).
        """
        if not self.cfg.exact_name_streets:
            return []
        names = self.kg.streets_by_name
        type_word = bool(_TYPE_WORD.search(p.street_name.lower()))
        found: list[int] = []
        for text in (p.street_core, p.street_name):
            # "ул. 10" is "Улица 10" first (a village street named by its number); only if no such
            # street exists is it read literally (a street called "10")
            for reading in dict.fromkeys((ul_digit_rewrite(text), text)):
                toks = [t for t in analyze(reading) if t not in TYPE_WORDS]
                if toks:
                    found.extend(names.get(frozenset(toks), []))
                if toks or type_word:
                    for num in numbers:
                        found.extend(names.get(frozenset((*toks, str(num))), []))
                        found.extend(names.get(frozenset((*toks, f"ulica_{num}", str(num))), []))
                if found:
                    break
            if found:
                break
        unique = sorted(set(found))[: 4 * MAX_EXACT_STREETS]
        scored = [(j, float(gs[j]) if len(gs) else 0.0) for j in unique]
        return self.kg.rank_streets(scored, p.municipality, p.settlement)[:MAX_EXACT_STREETS]

    # ------------------------------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------------------------------
    def _place_only(self, f: np.ndarray, p) -> Resolution | None:
        """A query that names nothing but a municipality or settlement ("Шуто Оризари", "Opština Karpoš"):
        its place record, else the municipality centroid (SPARQL AVG)."""
        if not p.mentions or p.landmark or [t for t in analyze(p.street_name) if t not in TYPE_WORDS]:
            return None
        pf = np.where(self.is_place, f, 0.0)
        if float(pf.max()) > 0:
            return self._res(int(top_k_indices(pf, 1)[0]), "place", "place-record")
        return self._fallback(p.municipality)

    def _general(self, f: np.ndarray, p, route: str = "general") -> Resolution:
        f = self._boost(f, p)
        top = float(f.max()) if f.size else 0.0
        if top <= 0:
            return self._fallback(p.municipality)
        i0 = int(top_k_indices(f, 1)[0])
        if self.cfg.place_margin > 0 and self.is_place[i0]:
            # a settlement record repeats its name in the name and place fields, so it outscores a same-named
            # school or shop ("ОУ Гоце Делчев, Аеродром" -> the village): a close non-place candidate wins
            alt = np.where(self.is_place, 0.0, f)
            if float(alt.max()) >= (1.0 - self.cfg.place_margin) * top:
                f = alt
                top = float(f.max())
                i0 = int(top_k_indices(f, 1)[0])
        if not self.cfg.use_ties:
            return self._res(i0, route, "top1")
        tied = np.flatnonzero(f >= (1.0 - self.cfg.tie_eps) * top)
        if len(tied) > 1 and self.cfg.tie_gap > 0:
            # a chain of scores: stop at the first drop larger than tie_gap ("Кај Џино" x2 at 1.0 must not be
            # outvoted by eighteen records of a street at 0.96)
            order = tied[np.lexsort((tied, -f[tied]))]
            drops = np.flatnonzero(f[order][:-1] - f[order][1:] > self.cfg.tie_gap)
            tied = order[: int(drops[0]) + 1] if len(drops) else order
        tied = tied[np.lexsort((tied, -f[tied]))]
        if len(tied) == 1:
            return self._res(i0, route, "top1")
        return self._res(self._choose(tied, f[tied]), route, f"tie-medoid({len(tied)})")

    def _place_number(self, street: int, hn: HouseNumber, f_full: np.ndarray) -> Resolution | None:
        """(a) The number on one street, by SPARQL: exact, same number, else interpolated."""
        kg = self.kg
        rows = kg.objects_with_number(street, hn.num, hn.suffix)
        how = "exact"
        if not rows:
            rows = kg.objects_with_number(street, hn.num)
            how = "suffix"
        if rows:
            best = max(rows, key=lambda r: (float(f_full[r.row]) if r.row >= 0 else 0.0, -r.row))
            return self._row_res(best, "address", how)
        lo = kg.neighbour(street, hn.num, lower=True)
        hi = kg.neighbour(street, hn.num, lower=False)
        items = [
            Numbered(HouseNumber(r.num, r.suffix), r.lat, r.lon, r.row) for r in (lo, hi) if r is not None
        ]
        fix = resolve_number(hn, items)
        if fix is None:
            return None
        if fix.ref >= 0:
            return self._res(fix.ref, "address", fix.how)
        return Resolution(
            round(fix.lat, COORD_DECIMALS), round(fix.lon, COORD_DECIMALS), None, "address", fix.how
        )

    def _exact_on_streets(
        self, streets: Sequence[int], hn: HouseNumber, f_full: np.ndarray, name_tokens: Sequence[str]
    ) -> Resolution | None:
        """The exact number (then the same number with another suffix) on any of the exact-name streets, by
        one SPARQL query per street key; the first street in ``streets`` order that has it wins."""
        allowed = {j: rank for rank, j in enumerate(streets)}
        keys = sorted({self.kg.streets[j].key for j in streets})
        for suffix, how in ((hn.suffix, "exact"), (None, "suffix")):
            found: list[tuple[int, int, Row]] = []
            for key in keys:
                for j, row in self.kg.objects_with_number_on_key(key, hn.num, suffix):
                    key_tokens = self.kg.streets[j].key.split()
                    # a number that is part of the street's own name ("Улица 4") is not a house number here
                    if j in allowed and (str(hn.num) not in key_tokens or str(hn.num) in name_tokens):
                        found.append((allowed[j], j, row))
            if found:
                best_rank = min(f[0] for f in found)
                rows = [f[2] for f in found if f[0] == best_rank]
                best = max(rows, key=lambda r: (float(f_full[r.row]) if r.row >= 0 else 0.0, -r.row))
                return self._row_res(best, "address", how)
        return None

    def _address(self, p, g: np.ndarray, f_full: np.ndarray) -> Resolution | None:
        hn = p.hn
        assert hn is not None
        gs = self._street_scores(g)
        exact_streets = self._exact_streets(p, gs, numbers=[hn.num])
        name_tokens = [t for t in analyze(p.street_name) if t not in TYPE_WORDS]
        if exact_streets:
            hit = self._exact_on_streets(exact_streets, hn, f_full, name_tokens)
            if hit is not None:
                return hit
            first: Resolution | None = None
            for j in exact_streets[: self.cfg.max_streets]:
                key_tokens = self.kg.streets[j].key.split()
                eff: HouseNumber | None = hn
                if str(hn.num) in key_tokens and str(hn.num) not in name_tokens:
                    # the number belongs to the street's own name ("Улица 14"): look for another number
                    others = [c.value for c in p.number_candidates if c.value.num != hn.num]
                    eff = others[0] if others else None
                res = self._street_level(j, "address") if eff is None else self._place_number(j, eff, f_full)
                if res is not None and res.detail in ("exact", "suffix"):
                    return res
                if first is None:
                    first = res
            if first is None:
                # no numbered record on the named street: if the IR top-1 record has this number on a street
                # that matches as well as the best street-only match, it is the answer ("ул. 10 бр. 17" ->
                # "Улица 10 17"); otherwise the named street's own street-level point, then the place
                ir = self._ir_exact_number(hn, f_full, gs)
                first = (
                    ir or self._street_level(exact_streets[0], "address") or self._fallback(p.municipality)
                )
            return first
        # no street is named like the query (typos, aliases, POI names): the IR decides which street it is
        if not f_full.size or float(f_full.max()) <= 0:
            return None
        ir = self._ir_exact_number(hn, f_full, gs)
        if ir is not None:
            return ir
        t = int(top_k_indices(f_full, 1)[0])
        street_t = int(self.row_street[t])
        best_s = int(np.argmax(gs)) if len(gs) and float(gs.max()) > 0 else -1
        if self.kind[t] not in ("address", "street") or self.has_name[t]:
            return None  # a named object (POI, place): not an address with a missing number
        street = street_t if (self._street_ok(street_t, best_s, gs) and street_t >= 0) else best_s
        if street < 0:
            return None
        res = self._place_number(street, hn, f_full)
        return res or self._street_level(street, "address") or self._fallback(None)

    def _street_ok(self, street: int, best: int, gs: np.ndarray) -> bool:
        """Street ``street`` matches the street part of the query within the margin of the best match."""
        return street >= 0 and (
            best < 0 or float(gs[street]) >= (1.0 - self.cfg.street_margin) * float(gs[best])
        )

    def _ir_exact_number(self, hn: HouseNumber, f_full: np.ndarray, gs: np.ndarray) -> Resolution | None:
        """The IR top-1 record when it carries this house number on a street that matches the street part as
        well as the best street-only match does (an IR score comparison with the street margin)."""
        t = int(top_k_indices(f_full, 1)[0])
        t_hn = parse_housenumber(self.records[t].get("housenumber"))
        if t_hn is None or t_hn.num != hn.num:
            return None
        street_t = int(self.row_street[t])
        best_s = int(np.argmax(gs)) if len(gs) and float(gs.max()) > 0 else -1
        if self._street_ok(street_t, best_s, gs) or street_t < 0:
            return self._res(t, "address", "ir-top1")
        return None

    @staticmethod
    def _name_has_prep(rec: dict[str, Any]) -> bool:
        names = rec.get("names")
        name = names.get("name") if isinstance(names, dict) else None
        if rec.get("kind") == "street" or not isinstance(name, str):
            return False
        return any(ascii_fold(w) in _PREP_WORDS for w in re.findall(r"[^\W\d_]+", name))

    def _is_poi_name(self, p, f: np.ndarray) -> bool:
        """The whole query is (the name of) one object, not "street + landmark". Never when the query shows a
        street part (``бб``, a street-type word). Otherwise yes when nothing precedes the preposition,
        when the IR top-1 record's own name contains a landmark preposition, or when its name field covers
        every query word (place and city words aside)."""
        if p.bb or _TYPE_WORD.search(p.street_name.lower()):
            return False
        if (
            not [t for t in analyze(p.street_name) if t not in TYPE_WORDS]
            or not f.size
            or float(f.max()) <= 0
        ):
            return (
                True  # nothing before the preposition ("Кај Џино"): there is no street to anchor a landmark
            )
        t = int(top_k_indices(f, 1)[0])
        if self.name_has_prep[t]:
            # the best match for the whole query is an object whose own name contains a landmark preposition
            # ("ресторан Кај Злате", a typo in "Жичница до Милениумски крст", "Кај Перо, Орце Николов"): the
            # preposition belongs to the name, whatever else the query says around it
            return True
        name = set(self.pr.documents.fields["name"][t])
        skip = {tok for m in p.mentions for tok in analyze(p.text[m.start : m.end])} | CITY_TOKENS
        words = [tok for tok in analyze(p.ir_text) if tok not in skip]
        return bool(name) and bool(words) and all(w in name for w in words)

    def _landmark(self, p, g: np.ndarray, gl: np.ndarray) -> Resolution | None:
        cfg = self.cfg
        score_l = np.where(self.has_name & ~self.is_segment, gl, 0.0)
        if score_l.max() <= 0:
            return None
        lidx = [int(i) for i in top_k_indices(score_l, cfg.landmark_candidates)]
        # prefer, among equally good IR candidates, a landmark that is unique in its settlement (KG count)
        best_s = float(score_l[lidx[0]])
        tied = [i for i in lidx if score_l[i] >= best_s - 1e-9]
        if len(tied) > 1:
            uniq = {i: self.kg.same_name_in_settlement(i) for i in tied}
            lidx = sorted(lidx, key=lambda i: (-round(float(score_l[i]), 9), uniq.get(i, 1), i))
        gs = self._street_scores(g)
        exact = self._exact_streets(p, gs)
        streets = list(exact)  # a street named exactly like the query excludes the fuzzy candidates
        if len(gs) and not exact:
            streets += [
                int(j)
                for j in np.argsort(-gs, kind="stable")[: cfg.max_streets]
                if gs[j] > 0 and int(j) not in exact
            ]
        if not streets:
            return self._res(lidx[0], "landmark", "landmark-only")
        exact_set = set(exact)
        pairs = []
        for li in lidx:
            for rank, j in enumerate(streets):
                s_street = (float(gs[j]) if len(gs) else 0.0) + (1.0 if j in exact_set else 0.0)
                pairs.append((-(float(score_l[li]) + s_street), rank, li, j))
        pairs.sort()
        for _, _, li, j in pairs:
            rows = self.kg.near_on_street(j, li, cfg.landmark_radius_m)
            rows = [r for r in rows if r.row >= 0]
            if not rows:
                continue
            if cfg.landmark_policy == "landmark":
                break
            pool = [r.row for r in rows if not self.is_segment[r.row]] or [r.row for r in rows]
            if cfg.landmark_policy == "nearest":
                return self._res(pool[0], "landmark", "nearest")  # the query orders by distance
            return self._res(self._choose(pool), "landmark", f"medoid({len(pool)})")
        return self._res(lidx[0], "landmark", "landmark-only")

    # ------------------------------------------------------------------------------------------
    # Driver
    # ------------------------------------------------------------------------------------------
    def _resolve_chunk(self, texts: Sequence[str]) -> list[Resolution]:
        cfg = self.cfg
        parsed = [parse_query(t, self.places) for t in texts]
        jobs: list[tuple[int, str, str]] = []
        for qi, p in enumerate(parsed):
            jobs.append((qi, "full", p.ir_text or p.text))
            if p.ir_text and analyze(p.ir_text) != analyze(p.text) and self._glued_word_in_index(p.text):
                jobs.append((qi, "raw", p.text))  # "Кордис1" is a name in the gazetteer: do not split it
            if cfg.use_address_route and p.hn is not None:
                jobs.append((qi, "street", p.street_name or p.street_core or p.street_text or p.ir_text))
            elif cfg.use_landmark_route and p.landmark:
                jobs.append((qi, "street", p.street_name or p.street_core or p.street_text))
                jobs.append((qi, "landmark", p.landmark))
        mats = self._fused([j[2] for j in jobs]) if jobs else np.zeros((0, self.n))
        rows: dict[tuple[int, str], np.ndarray] = {(j[0], j[1]): mats[k] for k, j in enumerate(jobs)}
        out: list[Resolution] = []
        for qi, p in enumerate(parsed):
            f = rows[(qi, "full")]
            if (qi, "raw") in rows:
                f = rows[(qi, "raw")]
            res: Resolution | None = None
            try:
                if cfg.use_address_route and p.hn is not None:
                    res = self._address(p, rows[(qi, "street")], f)
                elif (
                    cfg.use_landmark_route
                    and p.landmark
                    and (qi, "landmark") in rows
                    and not self._is_poi_name(p, f)
                ):
                    res = self._landmark(p, rows[(qi, "street")], rows[(qi, "landmark")])
            except Exception as exc:  # noqa: BLE001 - a route failure falls back to the general route
                log.warning("hybrid route failed (%s: %s); using the general route", type(exc).__name__, exc)
                res = None
            if res is None:
                res = self._place_only(f, p) if self.cfg.place_queries else None
            out.append(res if res is not None else self._general(f, p))
        return out

    def resolve_all(self, texts: Sequence[str]) -> list[Resolution | Exception]:
        """One resolution per text (an exception object in the slot of a text that could not be resolved)."""
        out: list[Resolution | Exception] = []
        for start in range(0, len(texts), _CHUNK):
            chunk = list(texts[start : start + _CHUNK])
            try:
                out.extend(self._resolve_chunk(chunk))
            except Exception as exc:  # noqa: BLE001 - redo text by text
                log.warning(
                    "hybrid chunk of %d failed (%s); retrying one by one", len(chunk), type(exc).__name__
                )
                for t in chunk:
                    try:
                        out.append(self._resolve_chunk([t])[0])
                    except Exception as exc1:  # noqa: BLE001
                        out.append(exc1)
        return out


__all__ = ["HybridConfig", "HybridResolver", "Resolution"]
