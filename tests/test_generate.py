"""Tests for the P2 generator: noise, K5 landmark rule, ambiguity filter, splits, leakage, determinism."""

from __future__ import annotations

import os
import random
import re
from pathlib import Path
from typing import Any

import pytest

from geoloc.generate import noise
from geoloc.generate.ambiguity import (
    CITY,
    AmbiguityIndex,
    GeoGrid,
    Scope,
    norm_hn,
    norm_street,
    norm_text,
)
from geoloc.generate.generator import GenConfig, generate_all
from geoloc.generate.kinds import (
    PREPOSITIONS,
    Built,
    Context,
    Drop,
    build_k1,
    build_k2,
    build_k4,
    build_k5,
    build_k6,
    build_k7,
)
from geoloc.generate.splits import SLICE_HELDOUT, SLICE_SEEN, SLICE_TRAIN, assign_slices, build_groups
from geoloc.generate.templates import (
    ends_with_number_token,
    generic_remainder,
    has_type_prefix,
    sane_housenumber,
    sane_street,
)
from geoloc.geo import haversine_m
from geoloc.io import read_jsonl

ROOT = Path(__file__).resolve().parents[1]
GAZETTEER = ROOT / "data" / "processed" / "gazetteer.jsonl"
QUERIES = ROOT / "data" / "queries"
HANDMADE = ROOT / "data" / "handmade"

# GEOLOC_STRICT_DATA=1: tests that need generated data FAIL (instead of skipping) when the data is missing.
STRICT = os.environ.get("GEOLOC_STRICT_DATA") == "1"


def skip_unless(condition: bool, reason: str) -> pytest.MarkDecorator:
    return pytest.mark.skipif(not condition and not STRICT, reason=reason)


LAT0, LON0 = 42.0, 21.43
DEG_LAT_M = 111_195.0  # metres per degree of latitude (R = 6,371 km)


def rec(
    osm_id: str,
    kind: str = "address",
    *,
    name: str | None = None,
    street: str | None = None,
    hn: str | None = None,
    north_m: float = 0.0,
    muni: str = "Центар",
    settlement: str = "Скопје",
    old_name: str | None = None,
    sq: str | None = None,
    tags: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Synthetic gazetteer record placed ``north_m`` metres north of a fixed origin."""
    label = name or (f"{street} {hn}" if street and hn else street) or osm_id
    return {
        "osm_id": osm_id,
        "kind": kind,
        "names": {"name": label, "name:sq": sq, "name:en": None, "old_name": old_name, "alt_name": None},
        "street": street,
        "housenumber": hn,
        "postcode": "1000",
        "settlement": settlement,
        "municipality": muni,
        "lat": LAT0 + north_m / DEG_LAT_M,
        "lon": LON0,
        "tags": tags or {},
    }


def dist(a: dict[str, Any], b: dict[str, Any]) -> float:
    return haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])


# --- text helpers ---------------------------------------------------------------------------------


def test_norm_text_folds_homoglyphs_and_transliterates() -> None:
    assert norm_text("Cкoпje") == "skopje"  # mixed script folded first
    assert norm_text("Ѓорче Петров") == norm_text("Gorce Petrov")
    assert norm_text("Нëna, Terezë!") == "nena tereze"
    assert (
        norm_street("ул. Партизански Одреди")
        == norm_street("Булевар Партизански одреди")
        == "partizanski odredi"
    )
    assert norm_street("Rruga Ilindenit") == "ilindenit"
    assert norm_hn("15 А") == norm_hn("15a") == "15a"


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("15", True), ("15а", True), ("15 А", True), ("15/2", True), ("108b", True), ("1/1", True),
        ("бб", False), ("ББ", False), ("00", False), ("0", False), ("18 лок 4", False), ("10А,10В", False),
        ("", False), (None, False), ("11-1", False), ("12345", False),
    ],
)  # fmt: skip
def test_sane_housenumber(value: str | None, ok: bool) -> None:
    assert sane_housenumber(value) is ok


def test_sane_street() -> None:
    assert sane_street("Партизански одреди")
    assert sane_street("Улица 4")
    assert sane_street("Кеј 13 Ноември")
    assert not sane_street("Тодор Чангов 41")
    assert not sane_street("808")
    assert not sane_street("бул. Кочо Рацин бб")
    assert not sane_street(None)


# --- noise ----------------------------------------------------------------------------------------


def _digits(text: str) -> str:
    return "".join(c for c in text if c.isdigit())


@pytest.mark.parametrize("seed", range(40))
def test_typos_never_touch_digits(seed: int) -> None:
    rng = random.Random(seed)
    words = ["Улица", "4", "Партизански", "15А", "Кеј", "13", "Ноември", "40/156"]
    out, edits = noise.apply_typos(words, rng, 2)
    assert [w for w in out if any(c.isdigit() for c in w)] == [
        w for w in words if any(c.isdigit() for c in w)
    ]
    assert _digits(" ".join(out)) == _digits(" ".join(words))
    assert len(edits) <= 2


def test_typo_word_edits_once_and_skips_non_words() -> None:
    assert noise.typo_word("15А", random.Random(1)) is None  # contains digits
    assert noise.typo_word("бр.", random.Random(1)) is None
    assert noise.typo_word("ул", random.Random(1)) is None  # too short
    for seed in range(200):
        res = noise.typo_word("Партизански", random.Random(seed))
        assert res is not None
        new, desc = res
        assert new != "Партизански"
        assert abs(len(new) - len("Партизански")) <= 1
        assert desc.startswith("typo:")


def test_typo_operations_all_reachable() -> None:
    seen = {noise.typo_word("Илинденска", random.Random(s))[1].split(":")[1] for s in range(300)}  # type: ignore[index]
    assert seen == {"sub", "kb", "del", "ins", "swap"}


def test_keyboard_neighbors() -> None:
    assert "с" in noise.keyboard_neighbors("а")
    assert "о" in noise.keyboard_neighbors("п")
    assert noise.keyboard_neighbors("?") == []


def test_truncate_and_abbreviate() -> None:
    assert noise.abbreviate_word("Булевар") == "бул."
    assert noise.abbreviate_word("Партизански") is None
    short = noise.truncate_word("Стокхолмска", random.Random(0))
    assert short is not None and short.endswith(".") and "Стокхолмска".startswith(short[:-1])
    assert noise.truncate_word("Кеј", random.Random(0)) is None


def test_k2_edits_leave_house_number_intact() -> None:
    street = rec("way/1", street="Партизански одреди", hn="15А")
    ctx = Context([street])
    for seed in range(150):
        res = build_k2(street, random.Random(seed), ctx)
        if isinstance(res, Built):
            assert res.edits
            assert re.search(r"(?<![\w/])15А(?![\w/])", res.text), res.text


# --- K5 landmark rule -----------------------------------------------------------------------------


def _k5_world() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    target = rec("way/10", street="Партизанска", hn="5")
    pois = [
        rec("node/1", "poi", name="Рамстор", north_m=100),  # valid landmark
        rec("node/2", "poi", name="Кафе Центар", north_m=60),  # name duplicated in the settlement
        rec("node/3", "poi", name="Кафе Центар", north_m=-90),
        rec("node/4", "poi", name="Далечна Пекара", north_m=180),  # > 150 m away
        rec("node/5", "poi", name="Автобуска", north_m=40, tags={"highway": "bus_stop"}),  # transit stop
        rec("node/6", "poi", name="Село Пекара", north_m=50, settlement="Драчево"),  # another settlement
        rec("node/7", "poi", name="Граничен Маркет", north_m=148),  # just inside 150 m
    ]
    return target, pois


def test_k5_landmark_candidates_rule() -> None:
    target, pois = _k5_world()
    ctx = Context([target, *pois])
    got = {p["osm_id"] for p in ctx.landmark_candidates(target)}
    assert got == {"node/1", "node/7"}
    for p in ctx.landmark_candidates(target):
        assert dist(target, p) <= 150.0


def test_k5_landmark_is_never_the_target_itself() -> None:
    poi_target = rec("node/20", "poi", name="Единствена Аптека", street="Партизанска", hn="3")
    other = rec("node/21", "poi", name="Соседна Пекара", north_m=30)
    ctx = Context([poi_target, other])
    assert [p["osm_id"] for p in ctx.landmark_candidates(poi_target)] == ["node/21"]
    for seed in range(30):
        res = build_k5(poi_target, random.Random(seed), ctx)
        assert isinstance(res, Built)
        assert "Единствена Аптека" not in res.text
        assert "Соседна Пекара" in res.text


def test_k5_text_has_bb_and_preposition_and_landmark_edit() -> None:
    target, pois = _k5_world()
    ctx = Context([target, *pois])
    seen_preps = set()
    for seed in range(60):
        res = build_k5(target, random.Random(seed), ctx)
        assert isinstance(res, Built)
        assert "бб" in res.text and "Партизанска" in res.text
        prep = [p for p in PREPOSITIONS if f", {p} " in res.text]
        assert len(prep) == 1
        seen_preps.add(prep[0])
        assert any(e in ("landmark:node/1", "landmark:node/7") for e in res.edits)
    assert seen_preps == set(PREPOSITIONS)


def test_k5_without_landmark_is_dropped() -> None:
    target = rec("way/10", street="Партизанска", hn="5")
    ctx = Context([target, rec("node/4", "poi", name="Далечна Пекара", north_m=400)])
    res = build_k5(target, random.Random(0), ctx)
    assert isinstance(res, Drop) and res.reason == "no_landmark"


def test_k5_drops_when_landmark_name_exists_far_away_in_scope() -> None:
    target = rec("way/10", street="Партизанска", hn="5", muni="Центар")
    near = rec("node/1", "poi", name="Рамстор", north_m=100)
    far = rec("node/9", "poi", name="Рамстор", north_m=5000, settlement="Драчево", muni="Центар")
    ctx = Context([target, near, far])
    # unique in the target's settlement, but the far POI (also in the municipality Центар) is in every scope
    results = [build_k5(target, random.Random(s), ctx) for s in range(40)]
    assert all(isinstance(r, Drop) and r.reason == "ambiguous" for r in results)


def test_geogrid_radius() -> None:
    a = rec("a", "poi", name="A", north_m=0)
    b = rec("b", "poi", name="B", north_m=140)
    c = rec("c", "poi", name="C", north_m=400)
    grid = GeoGrid([a, b, c])
    got = {r["osm_id"] for r, _ in grid.within(a["lat"], a["lon"], 150.0)}
    assert got == {"a", "b"}


# --- ambiguity filter -----------------------------------------------------------------------------


def test_address_ambiguity_distance_and_scope() -> None:
    t = rec("way/1", street="Илинденска", hn="5", north_m=0, muni="Центар")
    near = rec("way/2", street="Илинденска", hn="5", north_m=150, muni="Центар")  # within 200 m: fine
    far = rec("way/3", street="Илинденска", hn="5", north_m=900, muni="Карпош")
    other_no = rec("way/4", street="Илинденска", hn="7", north_m=900, muni="Карпош")
    idx = AmbiguityIndex([t, near, far, other_no])
    assert idx.address_ambiguous("Илинденска", "5", CITY, t)  # whole city: the Карпош copy is 900 m away
    assert not idx.address_ambiguous("Илинденска", "5", Scope("municipality", "Центар"), t)
    assert not idx.address_ambiguous("Илинденска", "5", Scope("municipality", "Карпош"), far)
    assert not idx.address_ambiguous("Илинденска", "7", CITY, other_no)
    assert idx.address_ambiguous("Илинденска", "5", CITY, near)  # near sees the far copy 750 m away


def test_address_ambiguity_matches_normalized_text() -> None:
    t = rec("way/1", street="Партизански одреди", hn="15 А", north_m=0)
    far = rec("way/2", street="Булевар Партизански Одреди", hn="15а", north_m=1000)
    idx = AmbiguityIndex([t, far])
    assert idx.address_ambiguous("Партизански одреди", "15 А", CITY, t)


def test_alias_ambiguity_old_name() -> None:
    street_a = rec("way/100", "street", street="Нова Улица", old_name="Стара Улица", muni="Центар")
    addr_a = rec("way/1", street="Нова Улица", hn="3", muni="Центар", north_m=0)
    # another municipality has a street whose CURRENT name is the old name, same number, far away
    addr_b = rec("way/2", street="Стара Улица", hn="3", muni="Карпош", north_m=2000)
    ctx = Context([street_a, addr_a, addr_b])
    assert ctx.old_aliases(addr_a) == ["Стара Улица"]
    res = [build_k4(addr_a, random.Random(s), ctx) for s in range(60)]
    drops = [r for r in res if isinstance(r, Drop)]
    built = [r for r in res if isinstance(r, Built)]
    assert drops and all(d.reason == "ambiguous" for d in drops)  # city / other-scope mentions are ambiguous
    for b in built:  # only municipality/settlement mentions that exclude the far copy survive
        assert "Центар" in b.text
        assert "Стара Улица" in b.text


def test_street_only_k4_ambiguity() -> None:
    s1 = rec("way/100", "street", street="Нова", old_name="Стара", muni="Центар", north_m=0)
    s2 = rec("way/101", "street", street="Стара", muni="Карпош", north_m=3000)
    ctx = Context([s1, s2])
    scope_city, scope_c = CITY, Scope("municipality", "Центар")
    assert ctx.amb.street_ambiguous("Стара", scope_city, s1)
    assert not ctx.amb.street_ambiguous("Стара", scope_c, s1)


def test_poi_name_ambiguity_k6() -> None:
    a = rec("node/1", "poi", name="Тинекс", north_m=0, muni="Центар")
    b = rec("node/2", "poi", name="Тинекс", north_m=1500, muni="Карпош")
    c = rec("node/3", "poi", name="Уникатна Продавница", north_m=0)
    ctx = Context([a, b, c])
    seen_drop = seen_ok = False
    for s in range(60):
        res = build_k6(a, random.Random(s), ctx)
        if isinstance(res, Drop):
            seen_drop = True
        else:
            seen_ok = True
            assert "Центар" in res.text  # only the municipality mention disambiguates
    assert seen_drop and seen_ok
    for s in range(20):
        assert isinstance(build_k6(c, random.Random(s), ctx), Built)


def test_k1_dropped_when_ambiguous_everywhere() -> None:
    t = rec("way/1", street="Илинденска", hn="5", north_m=0, muni="Центар")
    far = rec("way/3", street="Илинденска", hn="5", north_m=900, muni="Центар")
    ctx = Context([t, far])
    assert all(isinstance(build_k1(t, random.Random(s), ctx), Drop) for s in range(30))


def test_k7_albanian_forms() -> None:
    street = rec("way/100", "street", street="Мајка Тереза", sq="Nëna Terezë", muni="Чаир")
    addr = rec("way/1", street="Мајка Тереза", hn="5", muni="Чаир")
    poi = rec("node/1", "poi", name="Музеј", sq="Muzeu i Qytetit", muni="Чаир", north_m=500)
    ctx = Context([street, addr, poi])
    texts = [build_k7(addr, random.Random(s), ctx) for s in range(50)]
    assert all(isinstance(t, Built) for t in texts)
    assert all("5" in t.text and ("Ter" in t.text) for t in texts if isinstance(t, Built))
    assert any("Shkup" in t.text for t in texts if isinstance(t, Built))
    p = build_k7(poi, random.Random(0), ctx)
    assert isinstance(p, Built) and p.text.startswith("Muzeu i Qytetit")


# --- review fixes (C1, C2, I1, I3 and the minor items) ---------------------------------------------


def test_k4_dropped_when_old_name_is_a_current_street_far_away() -> None:
    """C1: the old name is also the current name of a street more than 200 m away inside the scope."""
    street_a = rec("way/100", "street", street="Македонија", old_name="Јужен Булевар", muni="Центар")
    addr_a = rec("way/1", street="Македонија", hn="31", muni="Центар", north_m=0)
    current = rec("way/101", "street", street="Јужен Булевар", muni="Центар", north_m=1000)
    on_current = rec("way/2", street="Јужен Булевар", hn="4", muni="Центар", north_m=1000)
    ctx = Context([street_a, addr_a, current, on_current])
    assert ctx.old_aliases(addr_a) == ["Јужен Булевар"]
    for seed in range(60):
        assert isinstance(build_k4(addr_a, random.Random(seed), ctx), Drop)
    # same setup but the "current" street is right next to the target: no conflict
    ctx2 = Context(
        [street_a, addr_a, rec("way/101", "street", street="Јужен Булевар", muni="Центар", north_m=50)]
    )
    assert any(isinstance(build_k4(addr_a, random.Random(seed), ctx2), Built) for seed in range(30))
    # street-only K4 (target is the street record) is dropped as well
    for seed in range(40):
        assert isinstance(build_k4(street_a, random.Random(seed), ctx), Drop)


def test_poi_name_subset_and_street_place_collisions() -> None:
    """C2: token-subset names, same-named streets and places make a K6 query ambiguous."""
    target = rec("node/1", "poi", name="Стопанска Банка", muni="Чаир", north_m=0)
    other = rec("node/2", "poi", name="Стопанска банка Скопје", muni="Центар", north_m=2000)
    ctx = Context([target, other])
    assert ctx.amb.name_ambiguous("Стопанска Банка", CITY, target)
    assert not ctx.amb.name_ambiguous("Стопанска Банка", Scope("municipality", "Чаир"), target)
    # the longer name is NOT a subset of the shorter one
    assert not ctx.amb.name_ambiguous("Стопанска банка Скопје", CITY, other)
    royal = rec("node/3", "poi", name="Royal", north_m=0)
    burger = rec("node/4", "poi", name="Royal Burger", north_m=6000)
    street = rec("way/5", "street", street="Бранко Гапо", north_m=1500)
    gapo = rec("node/6", "poi", name="Бранко Гапо", north_m=0)
    place = rec("node/7", "place", name="Градина", north_m=800)
    garden = rec("node/8", "poi", name="Градина", north_m=0)
    ctx = Context([royal, burger, street, gapo, place, garden])
    for t in (royal, gapo, garden):
        assert ctx.amb.name_ambiguous(t["names"]["name"], CITY, t)
        assert all(isinstance(build_k6(t, random.Random(s), ctx), Drop) for s in range(20))
    # bus stops count as collisions too
    stop = rec("node/9", "poi", name="Рамстор", north_m=900, tags={"highway": "bus_stop"})
    shop = rec("node/10", "poi", name="Рамстор", north_m=0)
    assert Context([stop, shop]).amb.name_ambiguous("Рамстор", CITY, shop, subset=False)
    # equal-only mode (K5 landmarks) does not use the subset rule
    assert not Context([royal, burger]).amb.name_ambiguous("Royal", CITY, royal, subset=False)


def test_k5_landmark_uniqueness_counts_stops_streets_and_places() -> None:
    target = rec("way/10", street="Партизанска", hn="5")
    ok = rec("node/1", "poi", name="Рамстор", north_m=100)
    stop_twin = rec("node/2", "poi", name="Кејот", north_m=60)
    stop = rec("node/3", "poi", name="Кејот", north_m=-1000, tags={"highway": "bus_stop"})
    street_twin = rec("node/4", "poi", name="Илинденска", north_m=70)
    street = rec("way/20", "street", street="Илинденска", north_m=5000)
    place_twin = rec("node/5", "poi", name="Железара", north_m=80)
    place = rec("node/6", "place", name="Железара", north_m=4000, settlement="Драчево")
    ctx = Context([target, ok, stop_twin, stop, street_twin, street, place_twin, place])
    assert {p["osm_id"] for p in ctx.landmark_candidates(target)} == {"node/1"}


def test_k5_numberless_flag_and_number_token_streets() -> None:
    assert Context.is_numberless(rec("a", street="X", hn=None))
    assert Context.is_numberless(rec("a", street="X", hn="ББ"))
    assert not Context.is_numberless(rec("a", street="X", hn="12"))
    numbered = rec("way/1", street="Skupi 5a", hn="3")
    poi = rec("node/1", "poi", name="Пекара", north_m=50)
    assert "K5" not in Context([numbered, poi]).eligible_ktypes(numbered)
    plain = rec("way/2", street="Скупи", hn="3")
    assert "K5" in Context([plain, poi]).eligible_ktypes(plain)


def test_truncation_keeps_five_letters_and_never_the_only_word() -> None:
    for seed in range(100):
        short = noise.truncate_word("Стокхолмска", random.Random(seed))
        assert short is not None and len(short) - 1 >= 5
    assert noise.truncate_word("Одреди", random.Random(0)) is None  # 6 letters: would keep fewer than 5
    street = rec("way/1", street="Партизански", hn="15")  # a single word: never truncated
    ctx = Context([street])
    for seed in range(200):
        res = build_k2(street, random.Random(seed), ctx)
        if isinstance(res, Built):
            assert not any(e.startswith("trunc:") for e in res.edits)
    two = rec("way/2", street="Стокхолмска Партизански", hn="15")
    ctx = Context([two])
    seen = [build_k2(two, random.Random(seed), ctx) for seed in range(300)]
    assert any(isinstance(r, Built) and any(e.startswith("trunc:") for e in r.edits) for r in seen)


def test_first_word_not_dropped_when_remainder_is_generic() -> None:
    for street in ("Партизански Пат", "Булевар Партизански Одреди", "Иван Ло", "Лазар 12", "Трета Глава"):
        r = rec("way/1", street=street, hn="15")
        ctx = Context([r])
        for seed in range(200):
            res = build_k2(r, random.Random(seed), ctx)
            if isinstance(res, Built):
                assert not any(e.startswith("drop:first_word") for e in res.edits), (street, res.edits)
    ok = rec("way/2", street="Иван Манолев", hn="15")
    ctx = Context([ok])
    assert any(
        isinstance(x, Built) and any(e.startswith("drop:first_word") for e in x.edits)
        for x in (build_k2(ok, random.Random(s), ctx) for s in range(300))
    )
    assert generic_remainder(["Пат"]) and generic_remainder(["Ло"]) and generic_remainder(["12"])
    assert not generic_remainder(["Манолев"]) and not generic_remainder(["Македонска", "Бригада"])


@pytest.mark.parametrize(
    "word", ["Улица-5", "Ul.", "Blvd.", "Bulevar", "бул", "булевар", "Булевар", "ул.", "Rruga", "Rr."]
)
def test_has_type_prefix_any_script(word: str) -> None:
    assert has_type_prefix([word, "Нешто"])


def test_has_type_prefix_negative_and_no_doubled_type_words() -> None:
    assert not has_type_prefix(["Партизански", "Одреди"])
    assert not has_type_prefix([])
    street = rec("way/1", street="Ul. 2", hn="5")
    ctx = Context([street])
    for seed in range(60):
        res = build_k1(street, random.Random(seed), ctx)
        assert isinstance(res, Built) and "ул." not in res.text and "улица" not in res.text


def test_sane_street_rejects_br_and_number_tokens() -> None:
    assert not sane_street("Улица бр. 5")
    assert not sane_street("Кочо Рацин бр.")
    assert ends_with_number_token("Skupi 5a") and ends_with_number_token("Улица 4")
    assert not ends_with_number_token("Кеј 13 Ноември") and not ends_with_number_token("")


def test_k1_uses_broj_sometimes() -> None:
    street = rec("way/1", street="Илинденска", hn="5")
    ctx = Context([street])
    texts = [build_k1(street, random.Random(s), ctx) for s in range(400)]
    assert any(isinstance(t, Built) and " број " in t.text for t in texts)
    assert sum(isinstance(t, Built) and " број " in t.text for t in texts) < 0.12 * len(texts)


def test_norm_hn_keeps_separators() -> None:
    assert norm_hn("15/2") == "15/2" != norm_hn("152")
    assert norm_hn("11-1") != norm_hn("111")
    assert norm_hn("15 А") == "15a" and norm_hn(None) == ""


# --- splits ---------------------------------------------------------------------------------------


def test_split_heldout_and_determinism() -> None:
    records = [
        rec(f"way/{i}", street="X", hn=str(i), muni="Гази Баба" if i % 7 == 0 else "Центар")
        for i in range(1, 800)
    ]
    s1 = assign_slices(records, 1)
    s2 = assign_slices(list(reversed(records)), 1)
    assert s1 == s2  # order independent
    assert all((s1[r["osm_id"]] == SLICE_HELDOUT) == (r["municipality"] == "Гази Баба") for r in records)
    seen = sum(1 for r in records if s1[r["osm_id"]] == SLICE_SEEN)
    train = sum(1 for r in records if s1[r["osm_id"]] == SLICE_TRAIN)
    assert 0.08 < seen / (seen + train) < 0.20
    assert assign_slices(records, 2) != s1


def test_twins_land_on_the_same_side() -> None:
    # three copies of the same address (two within 50 m, one far away but the same municipality), a POI twin
    # pair with the same name, and a heldout twin that sits in another municipality
    records = []
    for i in range(300):
        records.append(rec(f"way/{1000 + i}", street=f"Улица {i}", hn="5", north_m=i * 500.0))
    twins = [
        rec("way/1", street="Илинденска", hn="5", north_m=0),
        rec("way/2", street="Булевар Илинденска", hn="5", north_m=30),
        rec("node/3", "poi", name="Бурек Мања", north_m=3000),
        rec("way/4", "poi", name="Бурек Мања", north_m=3020),
        rec("way/5", street="Другоул", hn="9", north_m=9000, muni="Гази Баба"),
        rec("way/6", street="Другоул", hn="9", north_m=9020, muni="Центар"),
    ]
    for seed in range(40):
        s = assign_slices([*records, *twins], seed)
        assert s["way/1"] == s["way/2"]
        assert s["node/3"] == s["way/4"]
        assert s["way/5"] == SLICE_HELDOUT and s["way/6"] != SLICE_TRAIN  # twin of a held-out record is dev
    groups = build_groups(twins)
    assert groups["way/1"] == groups["way/2"] and groups["node/3"] == groups["way/4"]
    assert groups["way/1"] != groups["node/3"]


# --- determinism on a gazetteer subset ------------------------------------------------------------


@skip_unless(GAZETTEER.is_file(), "gazetteer not built")
def test_generation_is_deterministic_on_subset() -> None:
    records = read_jsonl(GAZETTEER)
    subset = records[::4]
    cfg = GenConfig(n_train=400, n_dev=80, n_heldout=20)
    a = generate_all(subset, cfg)
    b = generate_all(subset, cfg)
    assert a.train_queries == b.train_queries and a.train_keys == b.train_keys
    assert a.dev_queries == b.dev_queries and a.dev_keys == b.dev_keys
    assert len(a.train_queries) > 100 and len(a.dev_queries) > 20
    assert all(ok for _, ok, _ in a.leakage)
    assert (
        generate_all(subset, GenConfig(seed=7, n_train=400, n_dev=80, n_heldout=20)).train_queries
        != a.train_queries
    )


# --- leakage tests on the real outputs ------------------------------------------------------------

needs_outputs = skip_unless(
    (QUERIES / "train.jsonl").is_file() and GAZETTEER.is_file(),
    "data/queries or the gazetteer is missing (run python -m scripts.generate_queries)",
)


@pytest.fixture(scope="module")
def outputs() -> dict[str, Any]:
    out = {name: read_jsonl(QUERIES / f"{name}.jsonl") for name in ("train", "train_key", "dev", "dev_key")}
    out["gaz"] = {r["osm_id"]: r for r in read_jsonl(GAZETTEER)}
    return out


@needs_outputs
def test_no_target_overlap_between_train_and_dev(outputs: dict[str, Any]) -> None:
    train_ids = {k["osm_id"] for k in outputs["train_key"]}
    dev_ids = {k["osm_id"] for k in outputs["dev_key"]}
    assert train_ids and dev_ids
    assert not train_ids & dev_ids


@needs_outputs
def test_heldout_municipality_never_in_train(outputs: dict[str, Any]) -> None:
    assert not [k for k in outputs["train_key"] if k["municipality"] == "Гази Баба"]
    assert not [k for k in outputs["train_key"] if outputs["gaz"][k["osm_id"]]["municipality"] == "Гази Баба"]
    heldout = [k for k in outputs["dev_key"] if k["slice"] == "heldout"]
    assert 250 <= len(heldout) <= 450
    assert all(outputs["gaz"][k["osm_id"]]["municipality"] == "Гази Баба" for k in heldout)
    assert all(k["slice"] == "train" for k in outputs["train_key"])
    assert {k["slice"] for k in outputs["dev_key"]} == {"seen", "heldout"}


@needs_outputs
def test_no_dev_text_equals_a_train_text(outputs: dict[str, Any]) -> None:
    train_texts = {" ".join(q["text"].casefold().split()) for q in outputs["train"]}
    clash = [q["id"] for q in outputs["dev"] if " ".join(q["text"].casefold().split()) in train_texts]
    assert not clash


@needs_outputs
@pytest.mark.parametrize("split", ["train", "dev"])
def test_ids_match_one_to_one_and_have_only_text(outputs: dict[str, Any], split: str) -> None:
    queries, keys = outputs[split], outputs[f"{split}_key"]
    assert [q["id"] for q in queries] == [k["id"] for k in keys]
    assert len({q["id"] for q in queries}) == len(queries)
    assert all(set(q) == {"id", "text"} for q in queries)
    assert all(q["text"].strip() for q in queries)
    prefix = "tr" if split == "train" else "dv"
    assert all(q["id"].startswith(prefix) and len(q["id"]) == 8 for q in queries)
    assert all(
        set(k)
        == {
            "id",
            "lat",
            "lon",
            "osm_id",
            "ktype",
            "edits",
            "municipality",
            "settlement",
            "slice",
            "target_had_number",
        }
        for k in keys
    )


@needs_outputs
@pytest.mark.parametrize("split", ["train", "dev"])
def test_key_coordinates_equal_target_records(outputs: dict[str, Any], split: str) -> None:
    for k in outputs[f"{split}_key"]:
        rec_ = outputs["gaz"][k["osm_id"]]
        assert (k["lat"], k["lon"]) == (rec_["lat"], rec_["lon"])
        assert (k["municipality"], k["settlement"]) == (rec_["municipality"], rec_["settlement"])


@needs_outputs
def test_ktype_distribution_is_sane(outputs: dict[str, Any]) -> None:
    from collections import Counter

    c = Counter(k["ktype"] for k in outputs["train_key"])
    assert set(c) == {"K1", "K2", "K3", "K4", "K5", "K6", "K7"}
    n = sum(c.values())
    assert 0.14 <= c["K1"] / n <= 0.22 and 0.18 <= c["K2"] / n <= 0.26 and 0.18 <= c["K3"] / n <= 0.26
    assert c["K4"] / n <= 0.051 and c["K7"] / n <= 0.051


@needs_outputs
def test_k5_keys_point_to_landmarks_within_150m(outputs: dict[str, Any]) -> None:
    gaz = outputs["gaz"]
    n = 0
    for q, k in zip(outputs["dev"], outputs["dev_key"], strict=True):
        if k["ktype"] != "K5":
            continue
        lm = next(e.split(":", 1)[1] for e in k["edits"] if e.startswith("landmark:"))
        target, landmark = gaz[k["osm_id"]], gaz[lm]
        assert dist(target, landmark) <= 150.0 and lm != k["osm_id"]
        assert landmark["names"]["name"] in q["text"] and " бб" in q["text"]
        n += 1
    assert n > 100


@needs_outputs
def test_house_numbers_in_text_are_never_edited(outputs: dict[str, Any]) -> None:
    gaz = outputs["gaz"]
    for q, k in zip(outputs["train"], outputs["train_key"], strict=True):
        if k["ktype"] == "K2":
            assert gaz[k["osm_id"]]["housenumber"] in q["text"]


# --- handmade set ---------------------------------------------------------------------------------


@skip_unless(GAZETTEER.is_file() and (HANDMADE / "handmade.jsonl").is_file(), "missing data")
def test_handmade_set_points_to_real_records() -> None:
    gaz = {r["osm_id"]: r for r in read_jsonl(GAZETTEER)}
    queries = read_jsonl(HANDMADE / "handmade.jsonl")
    keys = read_jsonl(HANDMADE / "handmade_key.jsonl")
    assert len(queries) == len(keys) == 40
    assert [q["id"] for q in queries] == [k["id"] for k in keys]
    for q, k in zip(queries, keys, strict=True):
        rec_ = gaz[k["osm_id"]]
        assert (k["lat"], k["lon"]) == (rec_["lat"], rec_["lon"])
        assert k["source"] == "handwritten-style (generated from gazetteer, not collected from the web)"
        assert rec_["housenumber"] in q["text"]
        assert rec_["street"].split()[-1].lower() in q["text"].lower()
        assert k["ktype"] == "templated_institution"
    assert sum(k["slice"] == "heldout" for k in keys) >= 10
    train_ids = {k["osm_id"] for k in read_jsonl(QUERIES / "train_key.jsonl")}
    assert not train_ids & {k["osm_id"] for k in keys}  # no templated-institution target is a train target


@needs_outputs
def test_no_twin_between_dev_and_train_targets(outputs: dict[str, Any]) -> None:
    """I2: no dev target has a train target within 50 m with the same street+number or the same POI name."""
    from geoloc.generate.generator import twin_leaks

    assert twin_leaks(outputs["train_key"], outputs["dev_key"], outputs["gaz"]) == (0, 0)


@needs_outputs
def test_k5_keys_carry_target_had_number(outputs: dict[str, Any]) -> None:
    for split in ("train", "dev"):
        for k in outputs[f"{split}_key"]:
            if k["ktype"] == "K5":
                rec_ = outputs["gaz"][k["osm_id"]]
                assert k["target_had_number"] is (not Context.is_numberless(rec_))
            else:
                assert k["target_had_number"] is None
    dev_k5 = [k for k in outputs["dev_key"] if k["ktype"] == "K5"]
    assert sum(k["target_had_number"] is False for k in dev_k5) >= 40  # number-less targets come first
