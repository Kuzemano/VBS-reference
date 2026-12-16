"""Tests for the official metric (Predlog.md §5) and the evaluation harness."""

from __future__ import annotations

import math

import pytest

from geoloc.evaluate import _slice, evaluate, format_markdown, score_from_distance
from geoloc.geo import EARTH_RADIUS_M, haversine_m, is_valid_coord

# A reference point in Karpoš (the worked example's address area).
LAT0, LON0 = 42.00402, 21.40801


def north_of(lat: float, lon: float, metres: float) -> tuple[float, float]:
    """Point exactly `metres` north along the meridian (Haversine distance is then exact)."""
    return lat + math.degrees(metres / EARTH_RADIUS_M), lon


# ---------------------------------------------------------------- s(d)


@pytest.mark.parametrize(
    ("d", "expected"),
    [
        (0.0, 1.0),
        (25.0, 1.0),
        (50.0, 1.0),  # boundary: d <= 50 is a full hit
        (80.0, 1 - 30 / 950),  # worked example: 0.96842...
        (525.0, 0.5),  # midpoint of the linear ramp
        (1000.0, 0.0),  # boundary: d >= 1000 scores 0
        (1400.0, 0.0),  # worked example: municipality centre 1.4 km away
        (1e7, 0.0),
    ],
)
def test_score_values(d: float, expected: float) -> None:
    assert score_from_distance(d) == pytest.approx(expected, abs=1e-12)


def test_worked_example_rounds_to_0_968() -> None:
    assert round(score_from_distance(80.0), 3) == 0.968


def test_score_continuous_at_both_boundaries() -> None:
    eps = 1e-9
    assert score_from_distance(50.0 + eps) == pytest.approx(1.0, abs=1e-9)
    assert score_from_distance(50.0 + eps) < 1.0
    assert score_from_distance(1000.0 - eps) == pytest.approx(0.0, abs=1e-9)
    assert score_from_distance(1000.0 - eps) > 0.0


def test_score_monotone_non_increasing_and_bounded() -> None:
    prev = 1.0
    for i in range(0, 12001):
        s = score_from_distance(i * 0.1)
        assert 0.0 <= s <= 1.0
        assert s <= prev + 1e-15
        prev = s


@pytest.mark.parametrize("d", [math.nan, math.inf, -math.inf, -5.0, None, "80", True, 10**400])
def test_score_garbage_distance_is_zero(d: float) -> None:
    assert score_from_distance(d) == 0.0


def test_score_accepts_numpy_scalars() -> None:
    np = pytest.importorskip("numpy")
    for typ in (np.float32, np.float64, np.int64, np.int32):
        assert score_from_distance(typ(80)) == pytest.approx(1 - 30 / 950, abs=1e-6), typ
        assert score_from_distance(typ(40)) == 1.0
        assert score_from_distance(typ(2000)) == 0.0


# ---------------------------------------------------------------- Haversine


def test_haversine_zero_and_symmetric() -> None:
    assert haversine_m(LAT0, LON0, LAT0, LON0) == 0.0
    a = haversine_m(LAT0, LON0, 41.99, 21.43)
    b = haversine_m(41.99, 21.43, LAT0, LON0)
    assert a == pytest.approx(b, rel=1e-15)


def test_haversine_one_degree_latitude() -> None:
    # 1 degree along a meridian = R * pi / 180.
    assert haversine_m(41.0, 21.0, 42.0, 21.0) == pytest.approx(EARTH_RADIUS_M * math.pi / 180, rel=1e-12)


def test_haversine_east_west_shrinks_with_latitude() -> None:
    d = haversine_m(42.0, 21.0, 42.0, 21.001)
    # cos(42°) * R * 0.001° in radians ≈ 82.6 m
    assert d == pytest.approx(math.cos(math.radians(42.0)) * EARTH_RADIUS_M * math.radians(0.001), rel=1e-6)


def test_haversine_matches_independent_formula() -> None:
    # Spherical law of cosines is an independent formula for the same great-circle distance.
    pairs = [
        ((42.00402, 21.40801), (41.98, 21.47)),
        ((42.0, 21.3), (42.06, 21.56)),
        ((0.0, 0.0), (10.0, 20.0)),
    ]
    for (la1, lo1), (la2, lo2) in pairs:
        p1, p2, dl = math.radians(la1), math.radians(la2), math.radians(lo2 - lo1)
        central = math.acos(math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(dl))
        assert haversine_m(la1, lo1, la2, lo2) == pytest.approx(EARTH_RADIUS_M * central, rel=1e-9)


def test_north_of_helper_is_exact() -> None:
    lat, lon = north_of(LAT0, LON0, 80.0)
    assert haversine_m(LAT0, LON0, lat, lon) == pytest.approx(80.0, abs=1e-6)


@pytest.mark.parametrize(
    ("lat", "lon", "ok"),
    [
        (42.0, 21.4, True),
        (90, -180, True),
        (-90.0, 180.0, True),
        (90.0001, 21.4, False),
        (42.0, 180.0001, False),
        (math.nan, 21.4, False),
        (42.0, math.inf, False),
        ("42.0", 21.4, False),
        (None, 21.4, False),
        (True, 21.4, False),
        (10**400, 21.4, False),  # huge JSON integer must not raise OverflowError
    ],
)
def test_is_valid_coord(lat: object, lon: object, ok: bool) -> None:
    assert is_valid_coord(lat, lon) is ok


def test_is_valid_coord_numpy() -> None:
    np = pytest.importorskip("numpy")
    assert is_valid_coord(np.float32(42.0), np.float32(21.4))
    assert not is_valid_coord(np.float64("nan"), 21.4)


# ---------------------------------------------------------------- evaluate()


def _key(n: int = 4) -> list[dict]:
    ks = ["K1", "K1", "K3", "K5"]
    return [{"id": f"q{i}", "lat": LAT0 + i * 0.01, "lon": LON0, "ktype": ks[i % 4]} for i in range(n)]


def _exact(key: list[dict]) -> list[dict]:
    return [{"id": r["id"], "lat": r["lat"], "lon": r["lon"]} for r in key]


def test_perfect_predictions_score_one() -> None:
    key = _key()
    res = evaluate(_exact(key), key)
    assert res.overall.score == 1.0
    assert res.overall.acc == {50: 1.0, 100: 1.0, 500: 1.0}
    assert res.overall.median_d == 0.0
    assert res.n_missing == res.n_invalid == res.n_duplicate == res.n_extra == 0


def test_worked_example_end_to_end() -> None:
    key = [{"id": "q00017", "lat": LAT0, "lon": LON0, "ktype": "K3"}]
    lat, lon = north_of(LAT0, LON0, 80.0)
    res = evaluate([{"id": "q00017", "lat": lat, "lon": lon}], key)
    assert res.overall.score == pytest.approx(1 - 30 / 950, abs=1e-9)
    assert round(res.overall.score, 3) == 0.968
    lat, lon = north_of(LAT0, LON0, 1400.0)
    assert evaluate([{"id": "q00017", "lat": lat, "lon": lon}], key).overall.score == 0.0


def test_missing_prediction_counts_as_zero() -> None:
    key = _key()
    preds = _exact(key)[1:]  # q0 missing
    res = evaluate(preds, key)
    assert res.n_missing == 1
    assert res.overall.n == 4  # mean over ALL key ids, not over predictions
    assert res.overall.score == pytest.approx(0.75)
    assert res.per_query[0]["status"] == "missing"
    assert math.isinf(res.per_query[0]["d"])


def test_empty_predictions_score_zero() -> None:
    res = evaluate([], _key())
    assert res.overall.score == 0.0
    assert res.n_missing == 4
    assert math.isinf(res.overall.median_d)


@pytest.mark.parametrize(
    "bad",
    [
        {"lat": "42.0", "lon": 21.4},
        {"lat": math.nan, "lon": 21.4},
        {"lat": 42.0, "lon": math.inf},
        {"lat": 142.0, "lon": 21.4},
        {"lat": None, "lon": 21.4},
        {"lat": True, "lon": 21.4},
        {"lon": 21.4},
        {},
    ],
)
def test_invalid_coordinates_score_zero(bad: dict) -> None:
    key = _key(1)
    res = evaluate([{"id": "q0", **bad}], key)
    assert res.n_invalid == 1
    assert res.overall.score == 0.0


def test_duplicate_prediction_id_scores_zero() -> None:
    key = _key(2)
    preds = _exact(key) + [{"id": "q0", "lat": key[0]["lat"], "lon": key[0]["lon"]}]
    res = evaluate(preds, key)
    assert res.n_duplicate == 1
    assert res.overall.score == pytest.approx(0.5)


def test_extra_prediction_ids_are_ignored() -> None:
    key = _key(2)
    preds = _exact(key) + [{"id": "zzz", "lat": 0.0, "lon": 0.0}]
    res = evaluate(preds, key)
    assert res.n_extra == 1
    assert res.overall.score == 1.0


@pytest.mark.parametrize(("key_id", "pred_id"), [(7, "7"), ("1", 1), ("True", True)])
def test_id_type_mismatch_counts_as_missing(key_id: object, pred_id: object) -> None:
    key = [{"id": key_id, "lat": LAT0, "lon": LON0}]
    res = evaluate([{"id": pred_id, "lat": LAT0, "lon": LON0}], key)
    assert res.overall.score == 0.0
    assert res.n_missing == 1
    assert res.n_id_type_mismatch == 1


def test_float_id_never_matches_string_id() -> None:
    res = evaluate([{"id": 1.0, "lat": LAT0, "lon": LON0}], [{"id": "1", "lat": LAT0, "lon": LON0}])
    assert res.overall.score == 0.0 and res.n_missing == 1 and res.n_extra == 1


def test_same_typed_ids_match() -> None:
    key = [{"id": 7, "lat": LAT0, "lon": LON0}, {"id": "q00017", "lat": LAT0, "lon": LON0}]
    preds = [{"id": 7, "lat": LAT0, "lon": LON0}, {"id": "q00017", "lat": LAT0, "lon": LON0}]
    res = evaluate(preds, key)
    assert res.overall.score == 1.0
    assert res.n_id_type_mismatch == 0


def test_acc_thresholds_and_median() -> None:
    key = [{"id": f"q{i}", "lat": LAT0, "lon": LON0, "ktype": "K1"} for i in range(4)]
    dists = [10.0, 80.0, 300.0, 2000.0]
    preds = []
    for i, d in enumerate(dists):
        lat, lon = north_of(LAT0, LON0, d)
        preds.append({"id": f"q{i}", "lat": lat, "lon": lon})
    res = evaluate(preds, key)
    assert res.overall.acc[50] == 0.25
    assert res.overall.acc[100] == 0.5
    assert res.overall.acc[500] == 0.75
    assert res.overall.median_d == pytest.approx(190.0, abs=1e-6)
    expected = (1.0 + (1 - 30 / 950) + (1 - 250 / 950) + 0.0) / 4
    assert res.overall.score == pytest.approx(expected, abs=1e-9)


def test_per_ktype_and_group_breakdown() -> None:
    key = _key()
    for r in key:
        r["municipality"] = "Карпош" if r["ktype"] == "K1" else "Центар"
    preds = _exact(key)
    preds[3] = {"id": "q3", "lat": 0.0, "lon": 0.0}  # the K5 query is wrong
    res = evaluate(preds, key, group_fields=("municipality",))
    assert set(res.by_ktype) == {"K1", "K3", "K5"}
    assert res.by_ktype["K1"].score == 1.0 and res.by_ktype["K1"].n == 2
    assert res.by_ktype["K5"].score == 0.0
    assert res.by_group["municipality"]["Карпош"].score == 1.0
    assert res.by_group["municipality"]["Центар"].score == pytest.approx(0.5)
    md = format_markdown(res)
    assert "**overall**" in md and "K5" in md and "municipality=Центар" in md


def test_bad_key_raises() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        evaluate([], [{"id": "a", "lat": 1.0, "lon": 1.0}, {"id": "a", "lat": 1.0, "lon": 1.0}])
    with pytest.raises(ValueError, match="invalid coordinates"):
        evaluate([], [{"id": "a", "lat": "x", "lon": 1.0}])


def test_acc_thresholds_are_inclusive() -> None:
    st = _slice([50.0, 100.0, 500.0, 500.0000001], [1.0, 1.0, 1.0, 1.0])
    assert st.acc == {50: 0.25, 100: 0.5, 500: 0.75}


def test_key_rows_without_ktype_count_overall_only() -> None:
    key = [{"id": "a", "lat": LAT0, "lon": LON0, "ktype": "K1"}, {"id": "b", "lat": LAT0, "lon": LON0}]
    res = evaluate([{"id": "a", "lat": LAT0, "lon": LON0}], key)
    assert res.overall.n == 2 and res.overall.score == 0.5
    assert set(res.by_ktype) == {"K1"}


def test_key_row_without_id_raises_value_error() -> None:
    with pytest.raises(ValueError, match="without an id"):
        evaluate([], [{"lat": 1.0, "lon": 1.0}])


def test_markdown_handles_infinite_median() -> None:
    md = format_markdown(evaluate([], [{"id": "a", "lat": LAT0, "lon": LON0}]))
    assert "| inf |" in md and "id_type_mismatch=0" in md
