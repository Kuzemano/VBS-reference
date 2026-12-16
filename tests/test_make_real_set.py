import pytest

from scripts.make_real_set import build, main, parse_coords


def test_parse_coords_accepts_osm_copy_formats():
    assert parse_coords("41.99646, 21.43141") == (41.99646, 21.43141)
    assert parse_coords("41.99646 21.43141") == (41.99646, 21.43141)


@pytest.mark.parametrize("bad", ["", "41.99", "21.43141, 41.99646", "abc, def"])
def test_parse_coords_rejects_bad_or_swapped(bad):
    with pytest.raises(ValueError):
        parse_coords(bad)


def test_build_skips_example_and_flags_errors():
    rows = [
        {"text": "x", "coords": "41.99, 21.43", "note": "EXAMPLE ROW - delete"},
        {"text": "ул. Маџари 9, Скопје", "coords": "42.0036, 21.5034", "municipality": "Гази Баба"},
        {"text": "ул. Маџари 9, Скопје", "coords": "42.0036, 21.5034"},
        {"text": "bad", "coords": "21.5, 42.0"},
    ]
    queries, key, errors = build(rows)
    assert [q["id"] for q in queries] == ["real0001"]
    assert key[0]["municipality"] == "Гази Баба" and key[0]["kind"] == "unknown"
    assert len(errors) == 2


def test_main_semicolon_csv_with_bom_and_no_silent_overwrite(tmp_path):
    csv_path = tmp_path / "a.csv"
    csv_path.write_text(
        "text;coords;source_url;municipality;kind;note\n"
        '"ул. Маџари 9, Скопје";"42.0036, 21.5034";https://e.org;Гази Баба;school;\n',
        encoding="utf-8-sig",
    )
    out = tmp_path / "out"
    assert main(["--csv", str(csv_path), "--out", str(out)]) == 0
    assert (out / "real.jsonl").read_text(encoding="utf-8").count("\n") == 1
    assert main(["--csv", str(csv_path), "--out", str(out)]) == 1
    assert main(["--csv", str(csv_path), "--out", str(out), "--force"]) == 0
