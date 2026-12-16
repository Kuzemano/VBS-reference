"""The simple reference (reference/geocode.py, reference/score.py) must equal the project's baseline."""

import importlib.util
import json
from pathlib import Path

import pytest

from geoloc.evaluate import score_from_distance as project_score
from geoloc.io import read_jsonl
from geoloc.normalize import ascii_fold
from geoloc.predict import run
from geoloc.retrieval.baseline_text import tokenize as project_tokenize
from geoloc.retrieval.bm25 import record_text as project_record_text

ROOT = Path(__file__).resolve().parents[1]
GAZETTEER = ROOT / "data" / "processed" / "gazetteer.jsonl"
DEV = ROOT / "data" / "queries" / "dev.jsonl"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"reference_{name}", ROOT / "reference" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


geocode = _load("geocode")
score = _load("score")

TRICKY = [
    "ул. Партизански одреди бр. 15а, Скопје",
    "Cкoпje",  # Latin homoglyphs inside a Cyrillic word
    "Shuto Orizari",
    "Шуто Оризари",
    "Çair, Rr. Xhon Kenedi nr. 5, Shkup",
    "Ѓорче Петров",
    "Gjorche Petrov / Đorče",
    "ул.Skopska",  # Latin word glued to Cyrillic by punctuation
    "",
    "    ",
    "Straße Łódź Æble",
]


@pytest.mark.parametrize("text", TRICKY)
def test_normalization_equals_project(text):
    assert geocode.to_latin(text) == ascii_fold(text)
    assert geocode.tokenize(text) == project_tokenize(text)


def test_tokenize_example():
    assert geocode.tokenize("ул. Партизански одреди бр. 15а, Скопје") == [
        "partizanski",
        "odredi",
        "15a",
        "skopje",
    ]


def test_bm25_ties_go_to_the_first_document_and_no_match_is_none():
    index = geocode.BM25([["a", "b"], ["a", "b"], ["c"]])
    assert index.best(["a"]) == 0
    assert index.best(["c"]) == 2
    assert index.best(["zzz"]) is None
    assert geocode.BM25([]).best(["a"]) is None


@pytest.mark.parametrize("d", [0, 50, 50.1, 80, 500, 999.9, 1000, 5000])
def test_score_equals_project_metric(d):
    assert score.score_from_distance(d) == pytest.approx(project_score(d))


def test_score_worked_example():
    assert score.score_from_distance(80) == pytest.approx(0.968, abs=5e-4)


@pytest.mark.skipif(not GAZETTEER.is_file(), reason="needs data/processed/gazetteer.jsonl")
def test_record_text_and_normalization_equal_project_on_the_whole_gazetteer():
    for rec in read_jsonl(GAZETTEER):
        text = geocode.record_text(rec)
        assert text == project_record_text(rec)
        assert geocode.to_latin(text) == ascii_fold(text)


@pytest.mark.slow
@pytest.mark.skipif(not (GAZETTEER.is_file() and DEV.is_file()), reason="needs the gazetteer and dev queries")
def test_predictions_byte_identical_to_project_baseline(tmp_path, monkeypatch):
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    (inp / "gazetteer" / "gazetteer.jsonl").write_bytes(GAZETTEER.read_bytes())
    lines = DEV.read_text(encoding="utf-8").splitlines()[:300]
    (inp / "queries.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    run(inp, tmp_path / "old", mode="baseline")
    monkeypatch.setattr("sys.argv", ["geocode.py", "--input", str(inp), "--output", str(tmp_path / "new")])
    geocode.main()
    old = (tmp_path / "old" / "predictions.jsonl").read_bytes()
    new = (tmp_path / "new" / "predictions.jsonl").read_bytes()
    assert new == old
    assert len(new.splitlines()) == 300


def test_every_id_once_and_fallback_for_empty_text(tmp_path, monkeypatch):
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    gaz = [
        {"osm_id": "node/1", "kind": "address", "names": {"name": None}, "street": "Маџари",
         "housenumber": "9", "settlement": "Скопје", "municipality": "Гази Баба", "lat": 42.0, "lon": 21.5},
        {"osm_id": "node/2", "kind": "poi", "names": {"name": "Аптека Зегин"}, "street": None,
         "housenumber": None, "settlement": "Скопје", "municipality": "Карпош", "lat": 42.01, "lon": 21.4},
    ]  # fmt: skip
    (inp / "gazetteer" / "gazetteer.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in gaz) + "\n", encoding="utf-8"
    )
    queries = ['{"id": "a", "text": "Madzari 9"}', "not json", '{"id": "b", "text": ""}',
               '{"id": "a", "text": "x"}', '{"id": 7, "text": "zegin"}',
               '{"id": "c", "text": "nothing matches"}']  # fmt: skip
    (inp / "queries.jsonl").write_text("\n".join(queries) + "\n", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["geocode.py", "--input", str(inp), "--output", str(tmp_path / "out")])
    geocode.main()
    rows = [
        json.loads(x)
        for x in (tmp_path / "out" / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["id"] for r in rows] == ["a", "b", 7, "c"]
    assert rows[0]["osm_id"] == "node/1"
    assert rows[2]["osm_id"] == "node/2"
    assert "osm_id" not in rows[1] and "osm_id" not in rows[3]
