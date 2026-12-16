"""House-number parsing and placement (geo.py, P5)."""

from __future__ import annotations

import pytest

from geoloc.geo import (
    HouseNumber,
    Numbered,
    from_xy,
    haversine_m,
    parse_housenumber,
    resolve_number,
    score_from_distance,
    to_xy,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("15", HouseNumber(15)),
        ("15а", HouseNumber(15, "a")),
        ("15 А", HouseNumber(15, "a")),
        ("239 Б", HouseNumber(239, "b")),
        ("15-a", HouseNumber(15, "a")),
        ("15/2", HouseNumber(15, "", "2")),
        (7, HouseNumber(7)),
        ("бб", None),
        ("00", None),
        ("abc", None),
        ("", None),
        (None, None),
        (True, None),
        (1.5, None),
    ],
)
def test_parse_housenumber(raw, expected) -> None:
    assert parse_housenumber(raw) == expected


def test_cyrillic_and_latin_suffix_are_the_same() -> None:
    assert parse_housenumber("5в") == parse_housenumber("5v")


def test_score_function_worked_example() -> None:
    assert score_from_distance(80) == pytest.approx(0.968, abs=1e-3)
    assert score_from_distance(50) == 1.0 and score_from_distance(1400) == 0.0


def test_projection_roundtrip_and_scale() -> None:
    x, y = to_xy(42.001, 21.431)
    lat, lon = from_xy(x, y)
    assert (lat, lon) == pytest.approx((42.001, 21.431), abs=1e-9)
    x2, y2 = to_xy(42.001, 21.432)
    assert ((x2 - x) ** 2 + (y2 - y) ** 2) ** 0.5 == pytest.approx(
        haversine_m(42.001, 21.431, 42.001, 21.432), rel=2e-3
    )


def _items(*specs):
    """(number, lat) pairs on a north-south street at lon 21.4; the lat is the position."""
    return [Numbered(parse_housenumber(n), lat, 21.4, i) for i, (n, lat) in enumerate(specs)]


def test_exact_match_and_suffix_match() -> None:
    items = _items(("4", 42.01), ("6", 42.02), ("6а", 42.025), ("8", 42.03))
    assert resolve_number(HouseNumber(6), items).how == "exact"
    assert resolve_number(HouseNumber(6), items).lat == 42.02
    assert resolve_number(HouseNumber(6, "a"), items).lat == 42.025
    fix = resolve_number(HouseNumber(6, "b"), items)  # same number, other suffix: the plain number
    assert fix.how == "suffix" and fix.lat == 42.02
    fix = resolve_number(HouseNumber(4, "a"), _items(("4б", 42.04), ("4в", 42.05)))
    assert fix.how == "suffix" and fix.lat == 42.04  # lowest suffix when there is no plain number


def test_interpolation_between_same_parity_neighbours() -> None:
    items = _items(("2", 42.00), ("4", 42.01), ("8", 42.03), ("3", 42.015), ("9", 42.029))
    fix = resolve_number(HouseNumber(6), items)
    assert fix.how == "interpolated"
    assert fix.lat == pytest.approx(42.02)  # halfway between 4 and 8; the odd numbers 3 and 9 are ignored
    odd = resolve_number(HouseNumber(5), items)  # odd target: 3 and 9 are the neighbours
    assert odd.lat == pytest.approx(42.015 + (5 - 3) / (9 - 3) * (42.029 - 42.015))


def test_parity_is_dropped_on_a_side_without_it() -> None:
    items = _items(("2", 42.00), ("7", 42.03))
    fix = resolve_number(HouseNumber(4), items)  # lower 2 (even), higher 7 (odd, only choice)
    assert fix.how == "interpolated"
    assert fix.lat == pytest.approx(42.00 + (4 - 2) / (7 - 2) * 0.03)


def test_missing_neighbours_use_the_nearest_number() -> None:
    items = _items(("2", 42.00), ("4", 42.01))
    above = resolve_number(HouseNumber(20), items)
    assert above.how == "nearest" and above.lat == 42.01
    below = resolve_number(HouseNumber(1), _items(("5", 42.02), ("9", 42.03)))
    assert below.how == "nearest" and below.lat == 42.02
    assert resolve_number(HouseNumber(3), []) is None


def test_neighbours_too_far_apart_in_number_use_the_closer_one() -> None:
    items = _items(("2", 42.00), ("3000", 42.09))
    fix = resolve_number(HouseNumber(20), items, max_gap=1000)
    assert fix.how == "nearest" and fix.lat == 42.00


def test_duplicates_are_deterministic() -> None:
    items = _items(("6", 42.02), ("6", 42.03))
    assert resolve_number(HouseNumber(6), items) == resolve_number(HouseNumber(6), list(items))
    assert resolve_number(HouseNumber(6), items).lat == 42.02
