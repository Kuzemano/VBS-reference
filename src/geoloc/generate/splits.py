"""Leakage-safe split of target records (done BEFORE any query is generated).

1. Records are grouped into "twin groups": duplicate objects must land on the same side of the split.
   Two records are twins if they share (normalized street, normalized house number, municipality), or the
   same normalized street + house number within 50 m, or are POIs with the same normalized name within
   50 m, or are street records with the same normalized name in the same municipality.
2. Every record in a held-out municipality goes to slice ``heldout`` (dev only). Records of a twin group
   that contains a held-out record but lie outside the municipality go to ``seen`` (dev), never to train.
3. Every other group is assigned to ``train`` or ``seen`` (dev) by a seeded hash of the group key (its
   smallest ``osm_id``).

The split is a pure function of the gazetteer and the seed: it does not depend on iteration order.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from geoloc.generate.ambiguity import GeoGrid, norm_hn, norm_street, norm_text

HELDOUT_MUNICIPALITIES: tuple[str, ...] = ("Гази Баба",)
# One dev query per dev target and ~1,150 dev queries are needed outside the held-out municipality; a pure 10%
# hash share leaves only ~900 distinct eligible targets, so 14% of the targets go to dev
# (see reports/queries_stats.md).
DEV_FRACTION = 0.14
TWIN_RADIUS_M = 50.0

SLICE_TRAIN = "train"
SLICE_SEEN = "seen"
SLICE_HELDOUT = "heldout"


def derive_seed(seed: int, *parts: object) -> int:
    """Stable 64-bit sub-seed from a base seed and labels (Python's ``hash`` is salted, so it is not used)."""
    payload = "|".join([str(seed), *map(str, parts)]).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def hash_unit(seed: int, key: str) -> float:
    """Deterministic pseudo-random number in [0, 1) for one group key."""
    return derive_seed(seed, "split", key) / 2**64


def _addr_key(rec: dict[str, Any]) -> tuple[str, str] | None:
    if rec["kind"] in ("address", "poi") and rec.get("street") and rec.get("housenumber"):
        return norm_street(rec["street"]), norm_hn(rec["housenumber"])
    return None


class _UnionFind:
    def __init__(self, items: Iterable[str]) -> None:
        self.parent = {i: i for i in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # the smallest osm_id is the root, so the group key does not depend on the order of unions
            lo, hi = sorted((ra, rb))
            self.parent[hi] = lo


def build_groups(records: list[dict[str, Any]]) -> dict[str, str]:
    """``osm_id -> group key`` (smallest osm_id of the twin group; a lone record is its own group)."""
    uf = _UnionFind(r["osm_id"] for r in records)
    by_addr: dict[tuple[str, str, str], str] = {}
    by_street: dict[tuple[str, str], str] = {}
    for r in sorted(records, key=lambda x: x["osm_id"]):
        ak = _addr_key(r)
        if ak:
            first = by_addr.setdefault((*ak, r["municipality"]), r["osm_id"])
            uf.union(first, r["osm_id"])
        if r["kind"] == "street":
            first = by_street.setdefault((norm_street(r["names"]["name"]), r["municipality"]), r["osm_id"])
            uf.union(first, r["osm_id"])
    # near-duplicates (also across a municipality border): same street+number or same POI name within 50 m
    grid = GeoGrid(r for r in records if r["kind"] in ("address", "poi"))
    for r in records:
        if r["kind"] not in ("address", "poi"):
            continue
        ak = _addr_key(r)
        nk = norm_text(r["names"].get("name")) if r["kind"] == "poi" else None
        if not ak and not nk:
            continue
        for other, _d in grid.within(r["lat"], r["lon"], TWIN_RADIUS_M):
            if other["osm_id"] == r["osm_id"]:
                continue
            if (ak and _addr_key(other) == ak) or (
                nk and other["kind"] == "poi" and norm_text(other["names"].get("name")) == nk
            ):
                uf.union(r["osm_id"], other["osm_id"])
    return {r["osm_id"]: uf.find(r["osm_id"]) for r in records}


def assign_slices(
    records: list[dict[str, Any]],
    seed: int,
    *,
    heldout: Iterable[str] = HELDOUT_MUNICIPALITIES,
    dev_fraction: float = DEV_FRACTION,
) -> dict[str, str]:
    """``osm_id -> slice`` (``train`` / ``seen`` / ``heldout``) for every record."""
    held = set(heldout)
    groups = build_groups(records)
    held_groups = {groups[r["osm_id"]] for r in records if r["municipality"] in held}
    out: dict[str, str] = {}
    for r in records:
        g = groups[r["osm_id"]]
        if r["municipality"] in held:
            out[r["osm_id"]] = SLICE_HELDOUT
        elif g in held_groups or hash_unit(seed, g) < dev_fraction:
            out[r["osm_id"]] = SLICE_SEEN
        else:
            out[r["osm_id"]] = SLICE_TRAIN
    return out


def twin_stats(records: list[dict[str, Any]]) -> tuple[int, int]:
    """``(groups with more than one record, records in such groups)``."""
    sizes: dict[str, int] = defaultdict(int)
    for g in build_groups(records).values():
        sizes[g] += 1
    multi = [n for n in sizes.values() if n > 1]
    return len(multi), sum(multi)
