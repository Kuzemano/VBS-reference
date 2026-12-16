"""Output-contract tests for geoloc.predict."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from geoloc import predict
from geoloc.io import write_jsonl

ROOT = Path(__file__).resolve().parents[1]


def _rec(osm_id, name, street, hn, muni, lat, lon, kind="address"):
    return {
        "osm_id": osm_id,
        "kind": kind,
        "names": {"name": name, "name:sq": None, "name:en": None, "old_name": None, "alt_name": None},
        "street": street,
        "housenumber": hn,
        "postcode": None,
        "settlement": "Скопје",
        "municipality": muni,
        "lat": lat,
        "lon": lon,
        "tags": {"x": "ignored"},
    }


GAZ = [
    _rec("node/1", None, "Партизански одреди", "15", "Карпош", 42.00, 21.40),
    _rec("node/2", None, "Илинденска", "3", "Центар", 42.02, 21.44),
    _rec("node/3", "Рамстор", None, None, "Карпош", 42.04, 21.42, kind="poi"),
    _rec("way/4", None, "Илинденска", None, "Центар", 42.50, 21.90, kind="street"),  # not in the centre
]
GAZ_CENTRE = (42.02, 21.42)  # median over the address+poi records only


def _make_input(tmp_path: Path, query_lines: list[str] | None, gaz: list[dict] | None = None) -> Path:
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", GAZ if gaz is None else gaz)
    if query_lines is not None:
        (inp / "queries.jsonl").write_text("\n".join(query_lines) + "\n", encoding="utf-8", newline="\n")
    return inp


def _run(inp: Path, out: Path) -> tuple[predict.RunStats, list[dict], bytes]:
    stats = predict.run(inp, out)
    raw = (out / "predictions.jsonl").read_bytes()
    rows = [json.loads(line) for line in raw.decode("utf-8").split("\n") if line]
    return stats, rows, raw


def _q(qid, text) -> str:
    return json.dumps({"id": qid, "text": text}, ensure_ascii=False)


def _assert_valid(rows: list[dict]) -> None:
    for r in rows:
        assert math.isfinite(r["lat"]) and -90 <= r["lat"] <= 90
        assert math.isfinite(r["lon"]) and -180 <= r["lon"] <= 180


def test_one_line_per_id_same_order_and_type(tmp_path: Path) -> None:
    lines = [
        _q("q2", "Илинденска 3"),
        _q(7, "Partizanski odredi 15 Karpos"),  # integer id stays an integer
        _q("7", "Рамстор"),  # the string "7" is a different id from the integer 7
        _q("q1", "Рамстор"),
    ]
    _, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == ["q2", 7, "7", "q1"]
    assert [type(r["id"]) for r in rows] == [str, int, str, str]
    assert [r["osm_id"] for r in rows] == ["node/2", "node/1", "node/3", "node/3"]
    assert (rows[0]["lat"], rows[0]["lon"]) == (42.02, 21.44)
    _assert_valid(rows)


def test_duplicate_ids_first_occurrence_wins(tmp_path: Path, caplog) -> None:
    lines = [_q("a", "Илинденска 3"), _q("b", "Рамстор"), _q("a", "Партизански одреди 15")]
    with caplog.at_level("WARNING", logger="geoloc.predict"):
        stats, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == ["a", "b"]
    assert rows[0]["osm_id"] == "node/2"
    assert stats.n_duplicates == 1
    assert any("duplicate" in m for m in caplog.messages)


def test_malformed_lines_skipped_unless_id_recoverable(tmp_path: Path, caplog) -> None:
    lines = [
        _q("ok1", "Рамстор"),
        "this is not json at all",
        '{"id": "broken1", "text": "Рамстор"',  # truncated: id recoverable, text not
        '{"id": 42, "text": "unterminated}',  # integer id recovered
        "[1, 2, 3]",  # valid JSON but not an object
        '{"text": "no id"}',
        '{"id": null, "text": "null id"}',
        '{"id": true, "text": "bool id"}',
        '{"id": [1], "text": "list id"}',
        "",
        "   ",
        _q("ok2", "Илинденска 3"),
    ]
    with caplog.at_level("WARNING", logger="geoloc.predict"):
        stats, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == ["ok1", "broken1", 42, "ok2"]
    assert (rows[1]["lat"], rows[1]["lon"]) == GAZ_CENTRE
    assert (rows[2]["lat"], rows[2]["lon"]) == GAZ_CENTRE
    assert sum("malformed" in m for m in caplog.messages) == 6
    _assert_valid(rows)
    assert stats.n_output == 4


def test_empty_and_missing_text_use_fallback_centre(tmp_path: Path) -> None:
    lines = [
        _q("e1", ""),
        _q("e2", "   "),
        json.dumps({"id": "e3"}),
        json.dumps({"id": "e4", "text": None}),
        json.dumps({"id": "e5", "text": 123}),
        _q("nomatch", "qqqq wwww"),
    ]
    stats, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == ["e1", "e2", "e3", "e4", "e5", "nomatch"]
    assert all((r["lat"], r["lon"]) == GAZ_CENTRE for r in rows)
    assert all("osm_id" not in r for r in rows)
    assert stats.n_fallback_empty == 5
    assert stats.n_fallback_nomatch == 1


def test_fallback_centre_is_median_of_address_and_poi() -> None:
    assert predict.city_centre(GAZ) == GAZ_CENTRE
    assert predict.city_centre([]) == predict.FALLBACK_CONSTANT
    street_only = [_rec("n/1", None, None, None, "x", 1.0, 2.0, kind="street")]
    assert predict.city_centre(street_only) == (42.0, 21.43)


def test_empty_queries_file_gives_empty_output(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, [])
    (inp / "queries.jsonl").write_bytes(b"")
    stats, rows, raw = _run(inp, tmp_path / "out")
    assert raw == b"" and rows == [] and stats.n_output == 0
    assert (tmp_path / "out" / "predictions.jsonl").is_file()


def test_missing_queries_file_writes_empty_output_and_exit_1(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, None)
    rc = predict.main(["--input", str(inp), "--output", str(tmp_path / "out")])
    assert rc == 1
    assert (tmp_path / "out" / "predictions.jsonl").read_bytes() == b""


def test_bad_gazetteer_rows_are_skipped(tmp_path: Path, caplog) -> None:
    bad = [
        {"osm_id": "x/1", "kind": "address", "names": {}, "lat": None, "lon": 21.4},
        {"osm_id": "x/2", "kind": "address", "names": {}, "lon": 21.4},
        {"osm_id": "x/3", "kind": "address", "lat": "42.0", "lon": 21.4},
        {"osm_id": "x/4", "kind": "address", "lat": 91.0, "lon": 21.4},
        {"osm_id": "x/5", "kind": "address", "lat": 42.0, "lon": 181.0},
        {"osm_id": "x/6", "kind": "address", "lat": True, "lon": 21.4},
        {"osm_id": "x/7", "kind": "poi", "names": "not a dict", "street": 5, "lat": 42.0, "lon": 21.4},
        {"osm_id": "x/8"},
    ]
    inp = _make_input(tmp_path, [_q("a", "Партизански одреди 15"), _q("b", "x7")], gaz=[GAZ[0], *bad])
    with open(inp / "gazetteer" / "gazetteer.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        fh.write("garbage line\n[1]\n")
        fh.write('{"osm_id": "x/9", "lat": NaN, "lon": 21.4}\n')
    with caplog.at_level("WARNING"):
        stats, rows, _ = _run(inp, tmp_path / "out")
    assert stats.n_gazetteer == 2  # the good row and x/7 (valid coordinates, odd text fields)
    assert rows[0]["osm_id"] == "node/1"
    _assert_valid(rows)
    assert any("skipped" in m for m in caplog.messages)


def test_unreadable_or_empty_gazetteer_uses_constant_fallback(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, [_q("a", "Рамстор")], gaz=[])
    _, rows, _ = _run(inp, tmp_path / "out1")
    assert (rows[0]["lat"], rows[0]["lon"]) == (42.0, 21.43)
    (inp / "gazetteer" / "gazetteer.jsonl").unlink()  # missing file
    _, rows, _ = _run(inp, tmp_path / "out2")
    assert [(r["id"], r["lat"], r["lon"]) for r in rows] == [("a", 42.0, 21.43)]


def test_per_query_exception_falls_back() -> None:
    def boom(text: str):
        if "bad" in text:
            raise RuntimeError("kaboom")
        return GAZ[0]

    qs = [predict.QueryRow("a", "good"), predict.QueryRow("b", "bad"), predict.QueryRow("c", "good")]
    stats = predict.RunStats()
    rows = predict.build_predictions(qs, boom, (42.0, 21.43), stats)
    assert [r["id"] for r in rows] == ["a", "b", "c"]
    assert (rows[1]["lat"], rows[1]["lon"]) == (42.0, 21.43)
    assert rows[0]["lat"] == GAZ[0]["lat"]
    assert stats.n_fallback_error == 1


def test_invalid_coordinates_from_locate_are_replaced() -> None:
    for bad in (float("nan"), float("inf"), 1000.0, None, "42"):
        rows = predict.build_predictions(
            [predict.QueryRow("a", "t")], lambda _t, b=bad: {"lat": b, "lon": 21.0}, (42.0, 21.43)
        )
        assert (rows[0]["lat"], rows[0]["lon"]) == (42.0, 21.43)
    # an invalid centre is itself replaced by the constant
    rows = predict.build_predictions([predict.QueryRow("a", "")], lambda _t: None, (float("nan"), 1.0))
    assert (rows[0]["lat"], rows[0]["lon"]) == (42.0, 21.43)


def test_nan_is_never_written(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, [_q("a", "Партизански одреди 15")], gaz=[])
    with open(inp / "gazetteer" / "gazetteer.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for g in [*GAZ, {**GAZ[0], "osm_id": "n/9", "lat": float("nan")}]:
            fh.write(json.dumps(g, ensure_ascii=False) + "\n")  # Python writes the literal NaN
    _, rows, raw = _run(inp, tmp_path / "out")
    assert b"NaN" not in raw and b"Infinity" not in raw
    assert rows[0]["osm_id"] == "node/1"


def test_unicode_ids_and_text_roundtrip(tmp_path: Path) -> None:
    lines = [_q("запит-1", "Рамстор"), _q("q x", "Илинденска 3")]  # U+2028 inside an id
    _, rows, raw = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == ["запит-1", "q x"]
    assert b"\r" not in raw


def test_bom_and_crlf_input(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, None)
    body = _q("a", "Рамстор") + "\r\n" + _q("b", "Илинденска 3") + "\r\n"
    (inp / "queries.jsonl").write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    _, rows, _ = _run(inp, tmp_path / "out")
    assert [r["id"] for r in rows] == ["a", "b"]


def test_large_and_float_ids(tmp_path: Path) -> None:
    lines = ['{"id": 123456789012345678901234567890, "text": "Рамстор"}', '{"id": 1.5, "text": "Рамстор"}']
    _, rows, raw = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == [123456789012345678901234567890, 1.5]
    assert b"123456789012345678901234567890" in raw


def test_deterministic_bytes(tmp_path: Path) -> None:
    texts = ["Рамстор", "Илинденска 3", "Partizanski 15", "", "xx"] * 20
    inp = _make_input(tmp_path, [_q(f"q{i}", t) for i, t in enumerate(texts)])
    _, _, raw1 = _run(inp, tmp_path / "o1")
    _, _, raw2 = _run(inp, tmp_path / "o2")
    assert raw1 == raw2 and len(raw1) > 0


def test_cli_defaults_from_env_vars(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, [_q("a", "Рамстор")])
    out = tmp_path / "out"
    env = {**os.environ, "GEOLOC_INPUT": str(inp), "GEOLOC_OUTPUT": str(out), "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "geoloc.predict"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    got = json.loads((out / "predictions.jsonl").read_text(encoding="utf-8"))
    assert got == {"id": "a", "lat": 42.04, "lon": 21.42, "osm_id": "node/3"}
    assert "ms/query" in proc.stderr


@pytest.mark.parametrize("mode", ["pure", "hybrid"])
def test_other_modes_alias_baseline(tmp_path: Path, mode: str) -> None:
    inp = _make_input(tmp_path, [_q("a", "Рамстор")])
    assert predict.main(["--input", str(inp), "--output", str(tmp_path / "o"), "--mode", mode]) == 0
    got = json.loads((tmp_path / "o" / "predictions.jsonl").read_text(encoding="utf-8"))
    assert got["osm_id"] == "node/3"
