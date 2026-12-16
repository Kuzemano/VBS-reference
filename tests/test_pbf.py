"""Smoke test: the frozen source PBF exists, is unmodified and pyosmium can read its header."""

from __future__ import annotations

import hashlib
from pathlib import Path

import osmium  # dev dependency: a missing install must FAIL this test, not skip it

PBF = Path(__file__).resolve().parents[1] / "data" / "macedonia-261212.osm.pbf"
PBF_SHA256 = "6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78"


def test_pbf_present() -> None:
    assert PBF.is_file(), f"source PBF missing: {PBF}"


def test_pbf_checksum_unchanged() -> None:
    h = hashlib.sha256()
    with open(PBF, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    assert h.hexdigest() == PBF_SHA256


def test_pyosmium_reads_header() -> None:
    reader = osmium.io.Reader(str(PBF), osmium.osm.osm_entity_bits.NOTHING)
    try:
        header = reader.header()
        box = header.box()
        assert box.valid()
        # Skopje (~42.0 N, 21.43 E) lies inside the extract's bounding box.
        assert box.contains(osmium.osm.Location(21.43, 42.0))
        assert header.get("osmosis_replication_timestamp", "").startswith("2026-12-12")
    finally:
        reader.close()


def test_pyosmium_reads_entities_in_skopje() -> None:
    """Read real entities: tagged address nodes inside the Skopje bbox from Predlog.md §3.5."""
    n = 0
    fp = osmium.FileProcessor(str(PBF), osmium.osm.NODE).with_filter(
        osmium.filter.KeyFilter("addr:housenumber")
    )
    for node in fp:
        loc = node.location
        if loc.valid() and 41.93 <= loc.lat <= 42.06 and 21.30 <= loc.lon <= 21.56:
            n += 1
    assert n > 1000
