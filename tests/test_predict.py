"""Output-contract tests for geoloc.predict."""

from __future__ import annotations

import json
import logging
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


def _run(
    inp: Path, out: Path, mode: str = predict.DEFAULT_MODE
) -> tuple[predict.RunStats, list[dict], bytes]:
    stats = predict.run(inp, out, mode)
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
    assert sum("skipping malformed line" in m for m in caplog.messages) == 6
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
    stats, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out", mode="pure")
    assert [r["id"] for r in rows] == ["e1", "e2", "e3", "e4", "e5", "nomatch"]
    assert all((r["lat"], r["lon"]) == GAZ_CENTRE for r in rows)
    assert all("osm_id" not in r for r in rows)
    assert stats.n_fallback_empty == 5
    assert stats.n_fallback_nomatch == 1
    # hybrid (the default) resolves "no match" inside its own street -> municipality -> city chain, so the
    # run-level no-match counter stays 0 but the row still lands on a city-level point without an osm_id
    stats, rows, _ = _run(_make_input(tmp_path / "h", lines), tmp_path / "out_h", mode="hybrid")
    assert [r["id"] for r in rows] == ["e1", "e2", "e3", "e4", "e5", "nomatch"]
    assert all((r["lat"], r["lon"]) == GAZ_CENTRE for r in rows[:5])
    assert "osm_id" not in rows[5]
    assert stats.n_fallback_empty == 5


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
    # the good row, x/3 (numeric-string latitude "42.0" is accepted) and x/7 (odd text fields)
    assert stats.n_gazetteer == 3
    assert rows[0]["osm_id"] == "node/1"
    _assert_valid(rows)
    assert any("1 bad lat/lon" not in m and "bad lat/lon" in m for m in caplog.messages)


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


def test_hybrid_mode_is_implemented_and_is_the_default(tmp_path: Path) -> None:
    """P5: hybrid (IR + knowledge graph) runs; an unknown mode is still rejected loudly."""
    inp = _make_input(tmp_path, [_q("a", "Рамстор")])
    assert predict.main(["--input", str(inp), "--output", str(tmp_path / "o"), "--mode", "hybrid"]) == 0
    assert (
        json.loads((tmp_path / "o" / "predictions.jsonl").read_text(encoding="utf-8"))["osm_id"] == "node/3"
    )
    assert predict.DEFAULT_MODE == "hybrid"
    with pytest.raises(NotImplementedError, match="not implemented yet"):
        predict.run(inp, tmp_path / "o2", "bogus")


def test_default_mode_is_hybrid() -> None:
    assert predict.DEFAULT_MODE == "hybrid"
    assert predict.run.__defaults__ is not None and predict.run.__defaults__[0] == "hybrid"


@pytest.mark.parametrize("mode", ["pure", "baseline", "hybrid"])
def test_cli_mode_runs_and_writes_candidates(tmp_path: Path, mode: str) -> None:
    inp = _make_input(tmp_path, [_q("a", "Рамстор"), _q("b", "Илинденска 3")])
    out, cand = tmp_path / "o", tmp_path / "cand.jsonl"
    assert (
        predict.main(
            ["--input", str(inp), "--output", str(out), "--mode", mode, "--candidates-out", str(cand)]
        )
        == 0
    )
    rows = [json.loads(x) for x in (out / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["id"] for r in rows] == ["a", "b"]
    assert rows[0]["osm_id"] == "node/3" and rows[1]["osm_id"] == "node/2"
    cands = [json.loads(x) for x in cand.read_text(encoding="utf-8").splitlines()]
    assert [c["id"] for c in cands] == ["a", "b"]
    assert cands[0]["candidates"][0]["osm_id"] == "node/3"
    assert all({"osm_id", "lat", "lon"} <= set(x) for c in cands for x in c["candidates"])


# ----------------------------------------------------------------------------------------------
# P3 review fixes: input robustness and "never an all-zero submission"
# ----------------------------------------------------------------------------------------------
def _write_raw(inp: Path, raw: bytes) -> None:
    (inp / "queries.jsonl").write_bytes(raw)


def test_cr_only_and_mixed_line_endings(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, None)
    raw = "\r".join([_q("a", "Рамстор"), _q("b", "Илинденска 3")]) + "\r"
    _write_raw(inp, raw.encode("utf-8"))
    _, rows, _ = _run(inp, tmp_path / "o1")
    assert [r["id"] for r in rows] == ["a", "b"]
    mixed = _q("a", "Рамстор") + "\r\n" + _q("b", "x") + "\r" + _q("c", "Илинденска 3") + "\n" + _q("d", "y")
    _write_raw(inp, mixed.encode("utf-8"))
    _, rows, _ = _run(inp, tmp_path / "o2")
    assert [r["id"] for r in rows] == ["a", "b", "c", "d"]
    assert rows[2]["osm_id"] == "node/2"


def test_unicode_line_separators_stay_inside_strings(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, None)
    line = '{"id": "a\\u2028b", "text": "Рамстор\u2028\u0085 x"}'  # raw U+2028/U+0085 in the text value
    _write_raw(inp, (line + "\n" + _q("b", "Рамстор") + "\n").encode("utf-8"))
    _, rows, _ = _run(inp, tmp_path / "o")
    assert [r["id"] for r in rows] == ["a\u2028b", "b"]


def test_mid_file_bom_and_odd_whitespace(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, None)
    raw = (
        "\ufeff"
        + _q("a", "Рамстор")
        + "\n"
        + "\ufeff"
        + _q("b", "Рамстор")
        + "\n"  # BOM glued to a later line (concatenated files)
        + "\u00a0"
        + _q("c", "Рамстор")
        + "\u00a0\n"  # NBSP both sides
        + "\f"
        + _q("d", "Рамстор")
        + "\n"
        + " \ufeff "
        + _q("e", "Рамстор")
        + "\n"
    )
    _write_raw(inp, raw.encode("utf-8"))
    _, rows, _ = _run(inp, tmp_path / "o")
    assert [r["id"] for r in rows] == ["a", "b", "c", "d", "e"]
    assert all(r["osm_id"] == "node/3" for r in rows)


def test_utf16_queries_are_decoded(tmp_path: Path) -> None:
    inp = _make_input(tmp_path, None)
    _write_raw(inp, (_q("a", "Рамстор") + "\n").encode("utf-16"))
    _, rows, _ = _run(inp, tmp_path / "o")
    assert [(r["id"], r["osm_id"]) for r in rows] == [("a", "node/3")]


def test_broken_line_then_valid_line_same_id(tmp_path: Path) -> None:
    lines = [
        '{"id": "x", "text": "Рамстор',  # broken: only the id is recoverable
        _q("y", "Илинденска 3"),
        _q("x", "Илинденска 3"),  # fully parsed: replaces the recovered-only row (and keeps its position)
        _q("x", "Рамстор"),  # later full duplicate: ignored (first full row wins)
        '{"id": "y", "text": "broken again',  # recovered-only after a full row: ignored
    ]
    stats, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [r["id"] for r in rows] == ["x", "y"]
    assert [r["osm_id"] for r in rows] == ["node/2", "node/2"]
    assert stats.n_duplicates == 3


def test_two_broken_lines_same_id_keep_first_then_fallback(tmp_path: Path) -> None:
    lines = ['{"id": "x", "text": "a', '{"id": "x", "text": "b']
    _, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out")
    assert [(r["id"], r["lat"], r["lon"]) for r in rows] == [("x", *GAZ_CENTRE)]


@pytest.mark.parametrize(
    ("line", "expected_id"),
    [
        ('{"id": 2.5, "text": "broken', 2.5),
        ('{"id": -0.5e-2, "text": "broken', -0.005),
        ('{"id": 1E3, "text": "broken', 1000.0),
        ('{"id": 7, "text": "broken', 7),
        ('{"id": 0, "text": "broken', 0),
        ('{"id": "s\\u0436", "text": "broken', "s\u0436"),
    ],
)
def test_ids_recovered_from_broken_lines_use_full_json_number_grammar(
    line: str, expected_id: object, tmp_path: Path
) -> None:
    _, rows, _ = _run(_make_input(tmp_path, [line]), tmp_path / "out")
    assert [r["id"] for r in rows] == [expected_id]
    assert type(rows[0]["id"]) is type(expected_id)


@pytest.mark.parametrize(
    "line",
    [
        '{"id": 007, "text": "broken',
        '{"id": 1.5x, "text": "broken',
        '{"id": 1., "text": "broken',
        '{"id": +1, "t',
    ],
)
def test_non_json_numbers_are_not_recovered_as_ids(line: str) -> None:
    assert predict.parse_query_line(line) is None


def test_deeply_nested_query_line_does_not_crash(tmp_path: Path) -> None:
    deep = '{"id": "deep", "text": "x", "z": ' + "[" * 100000 + "]" * 100000 + "}"
    _, rows, _ = _run(_make_input(tmp_path, [deep, _q("ok", "Рамстор")]), tmp_path / "out")
    assert [r["id"] for r in rows] == ["deep", "ok"]
    assert (rows[0]["lat"], rows[0]["lon"]) == GAZ_CENTRE


def test_gazetteer_with_invalid_utf8_midfile_valueerror_and_deep_nesting(tmp_path: Path, caplog) -> None:
    inp = _make_input(tmp_path, [_q("a", "Рамстор"), _q("b", "Илинденска 3")])
    good = (inp / "gazetteer" / "gazetteer.jsonl").read_bytes()
    first, rest = good.split(b"\n", 1)
    junk = (
        b'{"osm_id": "bad/1", "names": {"name": "\xff\xfe"}, "lat": 42.0, "lon": 21.4}\n'  # bad bytes
        b'{"x": 1'
        + b"0" * 5000
        + b"}\n"  # int too large: ValueError mid-file
        + b"[" * 100000
        + b"]" * 100000
        + b"\n"  # RecursionError
    )
    (inp / "gazetteer" / "gazetteer.jsonl").write_bytes(first + b"\n" + junk + rest)
    report: dict[str, int] = {}
    with caplog.at_level("INFO", logger="geoloc.predict"):
        records = predict.load_gazetteer(inp / "gazetteer" / "gazetteer.jsonl", report)
    # 4 good records + the invalid-UTF-8 line (replaced bytes, still a valid record)
    assert len(records) == 5
    assert report["dropped_invalid_json"] == 2 and report["lines"] == 7 and report["kept"] == 5
    _, rows, _ = _run(inp, tmp_path / "out")
    assert [r["osm_id"] for r in rows] == ["node/3", "node/2"]


def test_gazetteer_numeric_string_coordinates(tmp_path: Path) -> None:
    rows = [
        {**GAZ[0], "lat": "42.00", "lon": " 21.40 "},
        {**GAZ[1], "lat": "4.2e1", "lon": "21.44"},
        {**GAZ[2], "lat": "nan", "lon": "21.42"},
        {**GAZ[3], "lat": "1_0.0", "lon": "21.9"},
        {**GAZ[0], "osm_id": "x/1", "lat": "", "lon": "21.4"},
        {**GAZ[0], "osm_id": "x/2", "lat": "91", "lon": "21.4"},
        {**GAZ[0], "osm_id": "x/3", "lat": "inf", "lon": "21.4"},
    ]
    inp = _make_input(tmp_path, [_q("a", "Партизански одреди 15")], gaz=rows)
    recs = predict.load_gazetteer(inp / "gazetteer" / "gazetteer.jsonl")
    assert [(r["osm_id"], r["lat"], r["lon"]) for r in recs] == [
        ("node/1", 42.0, 21.4),
        ("node/2", 42.0, 21.44),
    ]
    _, out, _ = _run(inp, tmp_path / "out")
    assert (out[0]["osm_id"], out[0]["lat"], out[0]["lon"]) == ("node/1", 42.0, 21.4)


def test_parse_coord_edge_cases() -> None:
    from geoloc.geo import parse_coord

    assert parse_coord("42.5", "21") == (42.5, 21.0)
    assert parse_coord(42, 21.5) == (42.0, 21.5)
    for bad in (
        ("a", 1),
        (True, 1),
        (None, 1),
        ("1e999", 1),
        (float("nan"), 1),
        ("0x10", 1),
        ("-91", 1),
        (1, "181"),
    ):
        assert parse_coord(*bad) is None


def test_gazetteer_mostly_unusable_logs_error_and_continues(tmp_path: Path, caplog) -> None:
    inp = _make_input(tmp_path, [_q("a", "Партизански одреди 15")], gaz=[GAZ[0]])
    with open(inp / "gazetteer" / "gazetteer.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        fh.write("garbage\n[1]\n" + json.dumps({"lat": "x"}) + "\n")
    with caplog.at_level("INFO", logger="geoloc.predict"):
        stats, rows, _ = _run(inp, tmp_path / "out")
    errs = [r for r in caplog.records if r.levelno == logging.ERROR and "FEWER THAN 50%" in r.getMessage()]
    assert len(errs) == 1
    assert "1 invalid JSON, 1 non-object, 1 bad lat/lon" in errs[0].getMessage()
    assert stats.n_gazetteer == 1 and rows[0]["osm_id"] == "node/1"


def test_gazetteer_healthy_logs_info_summary(tmp_path: Path, caplog) -> None:
    inp = _make_input(tmp_path, [_q("a", "Рамстор")])
    with caplog.at_level("INFO", logger="geoloc.predict"):
        _run(inp, tmp_path / "out")
    summ = [r for r in caplog.records if "non-empty lines" in r.getMessage()]
    assert len(summ) == 1 and summ[0].levelno == logging.INFO
    assert "4 non-empty lines, 4 records kept" in summ[0].getMessage()


def _assert_all_fallback(rows: list[dict], ids: list, centre: tuple[float, float]) -> None:
    assert [r["id"] for r in rows] == ids
    assert all((r["lat"], r["lon"]) == centre for r in rows)
    assert all("osm_id" not in r for r in rows)


@pytest.mark.parametrize(
    "exc", [MemoryError(), RecursionError("deep"), RuntimeError("boom"), ValueError("v")]
)
@pytest.mark.parametrize("mode", ["baseline", "pure"])
def test_run_level_crash_in_index_still_writes_full_fallback(
    tmp_path: Path, monkeypatch, exc: BaseException, mode: str, caplog
) -> None:
    class Boom:
        def __init__(self, *_a, **_k) -> None:
            raise exc

        @classmethod
        def build(cls, *_a, **_k):
            raise exc

    monkeypatch.setattr(predict, "Bm25Baseline", Boom)
    monkeypatch.setattr(predict, "PureRetriever", Boom)
    lines = [_q("a", "Илинденска 3"), _q(7, "Рамстор"), "garbage", '{"id": "r", "text": "br', _q("a", "x")]
    with caplog.at_level("ERROR", logger="geoloc.predict"):
        stats, rows, _ = _run(_make_input(tmp_path, lines), tmp_path / "out", mode)
    _assert_all_fallback(rows, ["a", 7, "r"], GAZ_CENTRE)  # the gazetteer did load: real centre
    assert stats.fatal_error.startswith(type(exc).__name__)
    assert any("FATAL" in m for m in caplog.messages)


def test_run_level_crash_in_gazetteer_loading_uses_constant_centre(tmp_path: Path, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise RecursionError("deep")

    monkeypatch.setattr(predict, "load_gazetteer", boom)
    stats, rows, _ = _run(_make_input(tmp_path, [_q("a", "x"), _q("b", "y")]), tmp_path / "out")
    _assert_all_fallback(rows, ["a", "b"], predict.FALLBACK_CONSTANT)
    assert stats.fatal_error


def test_run_level_crash_during_prediction_still_writes_fallback(tmp_path: Path, monkeypatch) -> None:
    # build_predictions is also the fallback path and the provisional file's: fail only the real pass (call 2)
    real = predict.build_predictions
    calls = {"n": 0}

    def once(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise MemoryError
        return real(*a, **k)

    monkeypatch.setattr(predict, "build_predictions", once)
    stats, rows, _ = _run(_make_input(tmp_path, [_q("a", "Рамстор")]), tmp_path / "out", "pure")
    _assert_all_fallback(rows, ["a"], GAZ_CENTRE)
    assert stats.fatal_error.startswith("MemoryError")


def test_queries_read_failure_midway_keeps_recovered_ids(tmp_path: Path, monkeypatch) -> None:
    def partial(_path):
        yield predict.QueryRow("a", "Рамстор")
        yield predict.QueryRow("b", "Илинденска 3")
        raise OSError("disk went away")

    monkeypatch.setattr(predict, "iter_queries", partial)
    stats, rows, _ = _run(_make_input(tmp_path, [_q("zzz", "x")]), tmp_path / "out")
    assert [r["id"] for r in rows] == ["a", "b"]
    assert [r["osm_id"] for r in rows] == ["node/3", "node/2"]
    assert stats.queries_error.startswith("OSError")


def test_check_contract_repairs_instead_of_raising(caplog) -> None:
    rows = [
        {"id": "a", "lat": 42.0, "lon": 21.4, "osm_id": "n/1"},
        {"id": "b", "lat": float("nan"), "lon": 21.4, "osm_id": "n/2"},
        {"id": "c", "lat": 91.0, "lon": 21.4},
        {"id": "d", "lat": None, "lon": None},
        {"id": "e"},
        {"id": "a", "lat": 42.1, "lon": 21.4},  # repeated id: dropped
        {"id": 1, "lat": 42.0, "lon": 21.4},
        {"id": "1", "lat": 42.0, "lon": 21.4},  # different JSON type: kept
    ]
    stats = predict.RunStats()
    with caplog.at_level("ERROR", logger="geoloc.predict"):
        out = predict.check_contract(rows, (42.0, 21.43), stats)
    assert [r["id"] for r in out] == ["a", "b", "c", "d", "e", 1, "1"]
    assert out[0] == rows[0]
    assert [(r["lat"], r["lon"]) for r in out[1:5]] == [(42.0, 21.43)] * 4
    assert "osm_id" not in out[1]
    assert stats.n_contract_repairs == 5
    assert len([m for m in caplog.messages if m.startswith("contract:")]) == 5
    # an invalid centre falls back to the constant
    assert predict.check_contract([{"id": "a", "lat": 500, "lon": 0}], (float("nan"), 0.0))[0]["lat"] == 42.0


@pytest.mark.parametrize("mode", ["baseline", "pure", "hybrid"])
def test_candidates_out_top50_and_predictions_unchanged(tmp_path: Path, mode: str) -> None:
    lines = [_q("a", "Илинденска 3"), _q("b", ""), _q("c", "qqqq"), _q("a", "dup"), _q("d", "Рамстор Карпош")]
    inp = _make_input(tmp_path, lines)
    _, rows0, raw0 = _run(inp, tmp_path / "plain", mode)
    cand = tmp_path / "cand" / "c.jsonl"
    predict.run(inp, tmp_path / "with", mode, candidates_out=cand)
    assert (tmp_path / "with" / "predictions.jsonl").read_bytes() == raw0
    crow = [json.loads(x) for x in cand.read_text(encoding="utf-8").splitlines()]
    assert [c["id"] for c in crow] == ["a", "b", "c", "d"]  # one per distinct id, same order as predictions
    assert crow[1]["candidates"] == [] and crow[2]["candidates"] == []
    top = {k: v for k, v in crow[0]["candidates"][0].items() if k != "score"}
    assert top == {"osm_id": "node/2", "lat": 42.02, "lon": 21.44}
    assert crow[3]["candidates"][0]["osm_id"] == "node/3"
    # rank 1 of the candidate list is exactly the prediction
    for r, c in zip(rows0, crow, strict=True):
        if c["candidates"]:
            assert (c["candidates"][0]["lat"], c["candidates"][0]["lon"]) == (r["lat"], r["lon"])
    # the CLI flag
    rc = predict.main(
        [
            "--input",
            str(inp),
            "--output",
            str(tmp_path / "o3"),
            "--mode",
            mode,
            "--candidates-out",
            str(tmp_path / "c3.jsonl"),
        ]
    )
    assert rc == 0 and (tmp_path / "c3.jsonl").is_file()


def test_candidates_cap_at_k(tmp_path: Path) -> None:
    gaz = [_rec(f"node/{i}", None, "Македонија", str(i), "Центар", 42.0 + i * 1e-4, 21.4) for i in range(80)]
    inp = _make_input(tmp_path, [_q("a", "Македонија")], gaz=gaz)
    cand = tmp_path / "c.jsonl"
    predict.run(inp, tmp_path / "o", "pure", candidates_out=cand)
    row = json.loads(cand.read_text(encoding="utf-8"))
    assert len(row["candidates"]) == 50
    # hybrid writes its resolved point first, then the IR top-50 it chose from
    predict.run(inp, tmp_path / "o", "hybrid", candidates_out=cand)
    assert len(json.loads(cand.read_text(encoding="utf-8"))["candidates"]) == 51
    predict.run(inp, tmp_path / "o", "baseline", candidates_out=cand)
    assert len(json.loads(cand.read_text(encoding="utf-8"))["candidates"]) == 50


def test_pure_build_failure_falls_back_to_baseline_ranker(tmp_path, monkeypatch) -> None:
    import geoloc.predict as P

    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    gaz = [
        {
            "osm_id": "node/1",
            "kind": "poi",
            "names": {"name": "Рамстор"},
            "street": None,
            "housenumber": None,
            "settlement": "Скопје",
            "municipality": "Центар",
            "lat": 42.0,
            "lon": 21.4,
        },
        {
            "osm_id": "node/2",
            "kind": "poi",
            "names": {"name": "Сити Мол"},
            "street": None,
            "housenumber": None,
            "settlement": "Скопје",
            "municipality": "Карпош",
            "lat": 42.01,
            "lon": 21.39,
        },
    ]
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", gaz)
    write_jsonl(inp / "queries.jsonl", [{"id": "q1", "text": "Сити Мол"}])

    def boom(*a, **k):
        raise RuntimeError("injected")

    monkeypatch.setattr(P.PureRetriever, "build", boom)
    P.run(inp, tmp_path / "out", mode="pure")
    from geoloc.io import read_jsonl

    rows = read_jsonl(tmp_path / "out" / "predictions.jsonl")
    assert rows == [{"id": "q1", "lat": 42.01, "lon": 21.39, "osm_id": "node/2"}]
