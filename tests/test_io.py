"""Tests for UTF-8 JSONL I/O, the gazetteer schema check and the evaluate CLI."""

from __future__ import annotations

import pytest

from geoloc.io import iter_jsonl, read_jsonl, validate_gazetteer_record, write_jsonl
from scripts import evaluate as evaluate_cli


def test_roundtrip_cyrillic_not_escaped(tmp_path) -> None:
    rows = [
        {"id": "q1", "text": "ул. Партизански одреди бр. 15, Скопје"},
        {"id": "q2", "text": "Rr. Ilindenit nr. 5"},
    ]
    p = tmp_path / "sub" / "q.jsonl"
    assert write_jsonl(p, rows) == 2
    raw = p.read_bytes()
    assert "Партизански".encode() in raw  # ensure_ascii=False
    assert b"\r\n" not in raw  # LF line endings on every OS
    assert read_jsonl(p) == rows


def test_malformed_lines_skipped_or_raise(tmp_path) -> None:
    p = tmp_path / "bad.jsonl"
    p.write_text('{"id": "a"}\n\nnot json\n[1, 2]\n{"id": "b"}\n', encoding="utf-8")
    assert [r["id"] for r in iter_jsonl(p)] == ["a", "b"]
    with pytest.raises(ValueError, match=":3:"):
        read_jsonl(p, strict=True)


def test_bom_tolerated(tmp_path) -> None:
    p = tmp_path / "bom.jsonl"
    p.write_bytes("\ufeff".encode() + '{"id": "Скопје"}\n'.encode())
    assert read_jsonl(p, strict=True) == [{"id": "Скопје"}]


def _record(**over) -> dict:
    rec = {
        "osm_id": "way/987654",
        "kind": "address",
        "names": {
            "name": "Партизански одреди 15",
            "name:sq": None,
            "name:en": None,
            "old_name": None,
            "alt_name": None,
        },
        "street": "Партизански одреди",
        "housenumber": "15",
        "postcode": "1000",
        "settlement": "Скопје",
        "municipality": "Карпош",
        "lat": 42.00402,
        "lon": 21.40801,
    }
    rec.update(over)
    return rec


def test_spec_example_record_is_valid() -> None:
    assert validate_gazetteer_record(_record()) == []


@pytest.mark.parametrize(
    ("over", "fragment"),
    [
        ({"kind": "building"}, "bad kind"),
        ({"housenumber": 15}, "housenumber"),
        ({"lat": "42.0"}, "bad lat"),
        ({"lon": 200.0}, "bad lon"),
        ({"names": {"name": "x"}}, "names missing"),
    ],
)
def test_invalid_records_flagged(over: dict, fragment: str) -> None:
    assert any(fragment in p for p in validate_gazetteer_record(_record(**over)))


def test_evaluate_cli(tmp_path, capsys) -> None:
    key = tmp_path / "key.jsonl"
    pred = tmp_path / "pred.jsonl"
    write_jsonl(
        key,
        [
            {"id": "q1", "lat": 42.0, "lon": 21.4, "ktype": "K1"},
            {"id": "q2", "lat": 42.0, "lon": 21.4, "ktype": "K6"},
        ],
    )
    write_jsonl(pred, [{"id": "q1", "lat": 42.0, "lon": 21.4}])
    assert evaluate_cli.main(["--pred", str(pred), "--key", str(key)]) == 0
    out = capsys.readouterr().out
    assert "| **overall** | 2 | 0.5000 |" in out
    assert "missing=1" in out


def test_write_jsonl_rejects_nan_and_inf(tmp_path) -> None:
    import math

    for bad in (math.nan, math.inf):
        with pytest.raises(ValueError):
            write_jsonl(tmp_path / "x.jsonl", [{"id": "a", "lat": bad, "lon": 21.4}])


def test_crlf_input_read(tmp_path) -> None:
    p = tmp_path / "crlf.jsonl"
    p.write_bytes(b'{"id": "a"}\r\n{"id": "b"}\r\n')
    assert [r["id"] for r in read_jsonl(p, strict=True)] == ["a", "b"]


def test_huge_int_coordinate_flagged_not_raised() -> None:
    assert any("bad lat" in p for p in validate_gazetteer_record(_record(lat=10**400)))


def test_evaluate_cli_malformed_prediction_lines_count_as_missing(tmp_path, capsys) -> None:
    key = tmp_path / "key.jsonl"
    pred = tmp_path / "pred.jsonl"
    write_jsonl(key, [{"id": "q1", "lat": 42.0, "lon": 21.4}, {"id": "q2", "lat": 42.0, "lon": 21.4}])
    pred.write_text('{"id": "q1", "lat": 42.0, "lon": 21.4}\n{"id": "q2", "lat": 42.0, \n', encoding="utf-8")
    assert evaluate_cli.main(["--pred", str(pred), "--key", str(key)]) == 0
    out = capsys.readouterr().out
    assert "| **overall** | 2 | 0.5000 |" in out and "missing=1" in out


# ---------------------------------------------------------------- P3 review fixes: robust reading
def test_iter_jsonl_survives_bad_bytes_huge_ints_and_deep_nesting(tmp_path, caplog) -> None:
    p = tmp_path / "bad.jsonl"
    p.write_bytes(
        b'{"id": "a"}\n'
        b'{"id": "b\xff\xfe"}\n'  # invalid UTF-8: replaced, line still parsed
        b'{"id": 1'
        + b"0" * 5000
        + b"}\n"  # ValueError from the int digit limit
        + b"[" * 100000
        + b"]" * 100000
        + b"\n"  # RecursionError
        b'{"id": "z"}\n'
    )
    st: dict[str, int] = {}
    with caplog.at_level("WARNING"):
        rows = list(iter_jsonl(p, stats=st))
    assert [r["id"] for r in rows] == ["a", "b��", "z"]
    assert st["lines"] == 5 and st["invalid_json"] == 2 and st["yielded"] == 3 and st["non_object"] == 0
    assert any("RecursionError" in m for m in caplog.messages)


def test_iter_jsonl_strict_still_raises_valueerror(tmp_path) -> None:
    deep = tmp_path / "deep.jsonl"
    deep.write_text("[" * 100000 + "]" * 100000 + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=":1:"):
        read_jsonl(deep, strict=True)
    huge = tmp_path / "huge.jsonl"
    huge.write_text('{"x": 1' + "0" * 5000 + "}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=":1:"):
        read_jsonl(huge, strict=True)
    badbytes = tmp_path / "bytes.jsonl"
    badbytes.write_bytes(b'{"id": "\xff"}\n')
    with pytest.raises(ValueError):  # UnicodeDecodeError is a ValueError
        read_jsonl(badbytes, strict=True)


def test_iter_jsonl_line_endings_bom_and_whitespace(tmp_path) -> None:
    sep = chr(0x2028)  # not a line break for file iteration: must stay inside the JSON string
    p = tmp_path / "mixed.jsonl"
    raw = (
        b'\xef\xbb\xbf{"id": 1}\r{"id": 2}\r\n\xef\xbb\xbf{"id": 3}\n'
        b'\xc2\xa0{"id": 4}\xc2\xa0\n\x0c{"id": 5}\n' + f'{{"id": "a{sep}b"}}\n'.encode()
    )
    p.write_bytes(raw)
    assert [r["id"] for r in iter_jsonl(p)] == [1, 2, 3, 4, 5, f"a{sep}b"]


def test_clean_line() -> None:
    from geoloc.io import clean_line

    assert clean_line(' ﻿ \t{"a": 1} ﻿ \r\n') == '{"a": 1}'
    assert clean_line("﻿﻿") == ""
