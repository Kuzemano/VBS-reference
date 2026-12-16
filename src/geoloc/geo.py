"""Geodesy helpers: Haversine distance and coordinate validation."""

from __future__ import annotations

import math
import numbers
import re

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
