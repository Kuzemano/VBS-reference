"""Geodesy helpers: Haversine distance and coordinate validation."""

from __future__ import annotations

import math
import numbers
import re
from collections.abc import Sequence
from dataclasses import dataclass

from geoloc.normalize import ascii_fold

# Mean Earth radius in metres (IUGG R1 rounded). Predlog.md §5 says "Haversine, in metres" without a radius;
# 6,371,000 m is the conventional value. Using 6,371,008.8 m instead would change distances by ~1.4 ppm,
# i.e. ~1.4 mm at 1 km, far below any scoring threshold.
EARTH_RADIUS_M: float = 6_371_000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two (lat, lon) points given in decimal degrees."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = phi2 - phi1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    # Clamp for floating-point safety (a can exceed 1 by ~1e-16 for antipodal points).
    a = min(1.0, max(0.0, a))
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def as_finite_float(val: object) -> float | None:
    """Return ``val`` as a finite float if it is a real number (not bool), else ``None``.

    Accepts Python and numpy ints/floats. Strings, bools, None, NaN, infinities and integers too large
    for a float all return ``None`` (never raise).
    """
    if isinstance(val, bool) or not isinstance(val, numbers.Real):
        return None
    try:
        f = float(val)
    except (OverflowError, ValueError, TypeError):
        return None
    return f if math.isfinite(f) else None


def is_valid_coord(lat: object, lon: object) -> bool:
    """True if lat/lon are finite real numbers (not bool) with lat in [-90, 90] and lon in [-180, 180]."""
    flat = as_finite_float(lat)
    flon = as_finite_float(lon)
    if flat is None or flon is None:
        return False
    return -90.0 <= flat <= 90.0 and -180.0 <= flon <= 180.0


_NUMERIC_STR = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def parse_coord(lat: object, lon: object) -> tuple[float, float] | None:
    """Lenient input parsing: like :func:`is_valid_coord` but also accepts finite numeric strings ("42.0").

    Returns ``(lat, lon)`` as floats, or ``None`` if either value is not a finite number or numeric string
    in range. Used for *reading* gazetteer rows only; output and answer-key coordinates stay strict.
    """
    vals: list[float] = []
    for v in (lat, lon):
        if isinstance(v, str):
            t = v.strip()
            if not _NUMERIC_STR.fullmatch(t):
                return None
            try:
                f = float(t)
            except ValueError:
                return None
            v = f if math.isfinite(f) else None
        f2 = as_finite_float(v)
        if f2 is None:
            return None
        vals.append(f2)
    if not is_valid_coord(vals[0], vals[1]):
        return None
    return vals[0], vals[1]


# ---------------------------------------------------------------------------------------------------
# P5: house numbers, local metric projection, interpolation, the scoring function
# ---------------------------------------------------------------------------------------------------
M_PER_DEG_LAT = 111_194.9266  # metres per degree of latitude (EARTH_RADIUS_M * pi / 180)


def score_from_distance(d_m: float) -> float:
    """Official per-query score ``s(d)``: 1 up to 50 m, linear down to 0 at 1000 m (Predlog.md section 5)."""
    if d_m <= 50.0:
        return 1.0
    if d_m >= 1000.0:
        return 0.0
    return 1.0 - (d_m - 50.0) / 950.0


@dataclass(frozen=True, order=True)
class HouseNumber:
    """A parsed house number: numeric part, one folded letter suffix and a sub-number.

    ``"15"`` -> (15, "", ""), ``"15а"`` / ``"15 А"`` / ``"15-a"`` -> (15, "a", ""),
    ``"15/2"`` -> (15, "", "2").
    """

    num: int
    suffix: str = ""
    sub: str = ""

    def __str__(self) -> str:
        return f"{self.num}{self.suffix}" + (f"/{self.sub}" if self.sub else "")

    @property
    def base(self) -> HouseNumber:
        """The number without suffix and sub-number."""
        return HouseNumber(self.num)


_HN_RE = re.compile(
    r"^\s*(?P<num>\d{1,5})\s*(?:[-/.]?\s*(?P<suf>[^\W\d_]))?\s*(?:[-/]\s*(?P<sub>\d{1,4}))?\s*$"
)


def parse_housenumber(value: object) -> HouseNumber | None:
    """Parse a gazetteer or query house number; ``None`` for ``бб``, free text and anything unparsable.

    Strings only for the structure; an int is accepted too. The letter suffix is folded to a plain Latin
    letter, so Cyrillic ``а`` and Latin ``a`` are the same suffix.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return HouseNumber(value) if 0 < value < 100_000 else None
    if not isinstance(value, str):
        return None
    m = _HN_RE.match(value)
    if not m:
        return None
    num = int(m.group("num"))
    if num <= 0:
        return None
    suf = m.group("suf") or ""
    if suf:
        suf = ascii_fold(suf)[:1]
    return HouseNumber(num, suf, m.group("sub") or "")


def to_xy(lat: float, lon: float, lat0: float = 42.0) -> tuple[float, float]:
    """Local equirectangular projection in metres (x east, y north); exact enough for a city (< 0.1 %)."""
    return (
        (lon - 21.43) * M_PER_DEG_LAT * math.cos(math.radians(lat0)),
        (lat - lat0) * M_PER_DEG_LAT,
    )


def from_xy(x: float, y: float, lat0: float = 42.0) -> tuple[float, float]:
    """Inverse of :func:`to_xy`: ``(lat, lon)``."""
    return lat0 + y / M_PER_DEG_LAT, 21.43 + x / (M_PER_DEG_LAT * math.cos(math.radians(lat0)))


@dataclass(frozen=True)
class Numbered:
    """A located house number on one street: the neighbour list of :func:`resolve_number`."""

    hn: HouseNumber
    lat: float
    lon: float
    ref: int = -1  # caller's handle (e.g. a gazetteer row index)


@dataclass(frozen=True)
class NumberFix:
    """Result of :func:`resolve_number`. ``how``: exact | suffix | interpolated | nearest | none."""

    lat: float
    lon: float
    how: str
    ref: int = -1  # the record the point comes from, for exact / suffix / nearest (-1 when interpolated)


def _lerp(a: Numbered, b: Numbered, t: float) -> tuple[float, float]:
    return a.lat + t * (b.lat - a.lat), a.lon + t * (b.lon - a.lon)


def resolve_number(
    target: HouseNumber, items: Sequence[Numbered], *, max_gap: int = 1000
) -> NumberFix | None:
    """Place ``target`` on a street given its located numbers ``items`` (all on the same street).

    Order: an exact match (same number and suffix), then a match on the number alone (``70`` vs ``70а``,
    ``70/1``), then interpolation between the nearest lower and the nearest higher number of the same parity
    (parity is dropped on a side that has none), then the nearest number. Duplicates of one number are
    averaged (a few metres apart in practice). ``None`` when ``items`` is empty.
    """
    if not items:
        return None
    exact = [it for it in items if it.hn.num == target.num and it.hn.suffix == target.suffix]
    if exact:
        same_sub = [it for it in exact if it.hn.sub == target.sub] or exact
        return NumberFix(same_sub[0].lat, same_sub[0].lon, "exact", same_sub[0].ref)
    same_num = [it for it in items if it.hn.num == target.num]
    if same_num:
        # prefer the plain number, then the lowest suffix: deterministic
        same_num.sort(key=lambda it: (it.hn.suffix != "", it.hn.suffix, it.hn.sub, it.ref))
        return NumberFix(same_num[0].lat, same_num[0].lon, "suffix", same_num[0].ref)

    def nearest(side: list[Numbered], want_lower: bool) -> Numbered | None:
        if not side:
            return None
        par = [it for it in side if (it.hn.num - target.num) % 2 == 0]
        pool = par or side
        pick = max if want_lower else min
        best = pick(it.hn.num for it in pool)
        grp = [it for it in pool if it.hn.num == best]
        grp.sort(key=lambda it: (it.hn.suffix, it.hn.sub, it.ref))
        return grp[0]

    lo = nearest([it for it in items if it.hn.num < target.num], True)
    hi = nearest([it for it in items if it.hn.num > target.num], False)
    if lo is not None and hi is not None and hi.hn.num - lo.hn.num <= max_gap:
        t = (target.num - lo.hn.num) / (hi.hn.num - lo.hn.num)
        lat, lon = _lerp(lo, hi, t)
        return NumberFix(lat, lon, "interpolated")
    if lo is not None and hi is not None:  # too far apart to trust a straight line: the closer one
        pick = lo if target.num - lo.hn.num <= hi.hn.num - target.num else hi
        return NumberFix(pick.lat, pick.lon, "nearest", pick.ref)
    one = lo or hi
    return NumberFix(one.lat, one.lon, "nearest", one.ref) if one is not None else None
