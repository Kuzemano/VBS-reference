"""Tests for the simple reference solution (reference/geocode.py, reference/score.py)."""

import importlib.util
import json
from pathlib import Path

import pytest

from geoloc.evaluate import score_from_distance as project_score
from geoloc.geo import haversine_m as project_haversine

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(f"reference_{name}", ROOT / "reference" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


geocode = _load("geocode")
score = _load("score")


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("ул. Партизански одреди бр. 15, Скопје", ["partizanski", "odredi", "15", "skopje"]),
        ("Partizanski odredi br.15 Skopje", ["partizanski", "odredi", "15", "skopje"]),
        ("Бул. Илинден", ["ilinden"]),
        ("Шуто Оризари", ["shuto", "orizari"]),
        ("Çair", ["cair"]),
        ("", []),
    ],
)
def test_normalize(text, words):
    assert geocode.normalize(text) == words


def test_record_text():
    rec = {"names": {"name": "Аптека", "old_name": None}, "street": "Маџари", "housenumber": "9",
           "settlement": "Скопје", "municipality": "Гази Баба"}  # fmt: skip
    assert geocode.record_text(rec) == "Аптека Маџари 9 Скопје Гази Баба"


def test_bm25_best_match_ties_and_no_match():
    bm25 = geocode.BM25([["a", "b"], ["a", "b"], ["c", "d"]])
    assert bm25.best(["c"]) == 2
    assert bm25.best(["a"]) == 0  # a tie goes to the first record
    assert bm25.best(["zzz"]) is None


def test_main_writes_one_line_per_query(tmp_path, monkeypatch):
    gaz = [
        {"osm_id": "node/1", "names": {}, "street": "Маџари", "housenumber": "9", "lat": 42.0, "lon": 21.5},
        {"osm_id": "node/2", "names": {"name": "Аптека Зегин"}, "lat": 42.01, "lon": 21.4},
    ]
    queries = [{"id": "a", "text": "Madzari 9"}, {"id": "b", "text": "zegin"}, {"id": "c", "text": "xyz"}]
    (tmp_path / "in" / "gazetteer").mkdir(parents=True)
    (tmp_path / "in" / "gazetteer" / "gazetteer.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in gaz), encoding="utf-8"
    )
    (tmp_path / "in" / "queries.jsonl").write_text(
        "\n".join(json.dumps(q) for q in queries), encoding="utf-8"
    )
    monkeypatch.setattr(
        "sys.argv", ["geocode.py", "--input", str(tmp_path / "in"), "--output", str(tmp_path / "out")]
    )
    geocode.main()
    lines = (tmp_path / "out" / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(x) for x in lines]
    assert [r["id"] for r in rows] == ["a", "b", "c"]
    assert rows[0]["osm_id"] == "node/1" and rows[1]["osm_id"] == "node/2"
    assert (rows[2]["lat"], rows[2]["lon"]) == geocode.SKOPJE_CENTRE


@pytest.mark.parametrize("d", [0, 50, 50.1, 80, 500, 999.9, 1000, 5000])
def test_score_matches_project_metric(d):
    assert score.score_from_distance(d) == pytest.approx(project_score(d))


def test_score_worked_example_and_distance():
    assert score.score_from_distance(80) == pytest.approx(0.968, abs=5e-4)
    args = (42.0, 21.4, 42.01, 21.41)
    assert score.haversine_m(*args) == pytest.approx(project_haversine(*args))


def test_score_main_counts_a_missing_answer_as_zero(tmp_path, capsys):
    (tmp_path / "p.jsonl").write_text('{"id": "a", "lat": 42.0, "lon": 21.4}\n', encoding="utf-8")
    (tmp_path / "k.jsonl").write_text(
        '{"id": "a", "lat": 42.0, "lon": 21.4}\n{"id": "b", "lat": 42.0, "lon": 21.4}\n', encoding="utf-8"
    )
    score.main(tmp_path / "p.jsonl", tmp_path / "k.jsonl")
    assert "score 0.5000" in capsys.readouterr().out
