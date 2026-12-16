"""Geodesy helpers: Haversine distance and coordinate validation."""

from __future__ import annotations

import math
import numbers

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
