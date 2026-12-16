"""The missing-number evaluation slice (scripts.make_missing_number)."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import make_rec

from geoloc.io import read_jsonl, write_jsonl
from scripts.make_missing_number import build_split, select_and_remove


def _fixture(tmp_path: Path):
    recs = [make_rec(f"node/{i}", street="Илинденска", hn=str(i), lat=42.0 + i * 1e-4) for i in range(1, 12)]
    # an exact duplicate of number 5 (building way next to the node) and a shop with the same address
    recs.append(make_rec("way/55", street="Илинденска", hn="5", lat=42.0005 + 2e-5))
    recs.append(make_rec("node/56", kind="poi", name="Кафе", street="Илинденска", hn="5", lat=42.0005 + 1e-5))
    # the same number 5 on the same street name 5 km away is NOT a duplicate
    recs.append(make_rec("node/57", street="Илинденска", hn="5", lat=42.05))
    # a street with only two numbers: not eligible (fewer than two would remain)
    recs += [make_rec("node/80", street="Тесна", hn="1"), make_rec("node/81", street="Тесна", hn="2")]
    recs.append(make_rec("way/9", kind="street", name="Илинденска", street="Илинденска"))
    gaz = tmp_path / "gaz.jsonl"
    write_jsonl(gaz, recs)
    queries = {
        "q5": "ул. Илинденска бр. 5",
        "q7": "Илинденска 7",
        "q9": "Ilindenska 9",
        "qnonum": "Илинденска",  # the query lost its number: not eligible
        "q80": "Тесна 1",
        "qpoi": "Кафе Илинденска 5",
    }
    keys = [
        {"id": "q5", "osm_id": "node/5", "ktype": "K1", "lat": 42.0005, "lon": 21.4},
        {"id": "q7", "osm_id": "node/7", "ktype": "K2", "lat": 42.0007, "lon": 21.4},
        {"id": "q9", "osm_id": "node/9", "ktype": "K3", "lat": 42.0009, "lon": 21.4},
        {"id": "qnonum", "osm_id": "node/3", "ktype": "K2", "lat": 42.0003, "lon": 21.4},
        {"id": "q80", "osm_id": "node/80", "ktype": "K1", "lat": 42.0, "lon": 21.4},
        {"id": "qpoi", "osm_id": "node/56", "ktype": "K6", "lat": 42.0005, "lon": 21.4},
    ]
    q = tmp_path / "q.jsonl"
    k = tmp_path / "k.jsonl"
    write_jsonl(q, [{"id": i, "text": t} for i, t in queries.items()])
    write_jsonl(k, keys)
    return gaz, q, k, recs, queries, keys


def test_selection_rules_and_duplicates(tmp_path: Path) -> None:
    _, _, _, recs, queries, keys = _fixture(tmp_path)
    chosen, removed, per_query = select_and_remove(recs, queries, keys, 100, seed=1)
    assert {c["id"] for c in chosen} == {"q5", "q7", "q9"}  # K1-K3, address target, number still in the text
    assert {"node/5", "way/55", "node/56"} <= removed  # the target and both exact duplicates
    assert "node/57" not in removed  # same street name and number, but 5 km away
    assert per_query["q5"] == 3 and per_query["q7"] == 1


def test_build_split_writes_a_ready_input_dir(tmp_path: Path) -> None:
    gaz, q, k, recs, _, _ = _fixture(tmp_path)
    stats = build_split("slice", gaz, q, k, tmp_path / "out", 2, seed=3)
    d = tmp_path / "out" / "slice"
    assert stats["queries"] == 2
    kept = {r["osm_id"] for r in read_jsonl(d / "gazetteer" / "gazetteer.jsonl")}
    keys = read_jsonl(d / "key.jsonl")
    assert len(read_jsonl(d / "queries.jsonl")) == 2
    for row in keys:
        assert row["osm_id"] not in kept  # a removed target is never in the gazetteer of its slice
        assert {"lat", "lon", "ktype", "removed"} <= set(row)  # the key keeps the true coordinates
    assert len(kept) == stats["gazetteer_records"] and len(kept) < len(recs)


def test_build_split_is_deterministic(tmp_path: Path) -> None:
    gaz, q, k, *_ = _fixture(tmp_path)
    build_split("a", gaz, q, k, tmp_path / "o1", 2, seed=3)
    build_split("a", gaz, q, k, tmp_path / "o2", 2, seed=3)
    for name in ("queries.jsonl", "key.jsonl", "gazetteer/gazetteer.jsonl"):
        assert (tmp_path / "o1" / "a" / name).read_bytes() == (tmp_path / "o2" / "a" / name).read_bytes()
    assert json.loads((tmp_path / "o1" / "a" / "key.jsonl").read_text(encoding="utf-8").splitlines()[0])
