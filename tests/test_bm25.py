"""Tests for the baseline text normalization and the BM25 index."""

from __future__ import annotations

import math

import numpy as np
import pytest

from geoloc.retrieval.baseline_text import to_ascii_latin, tokenize
from geoloc.retrieval.bm25 import Bm25Baseline, Bm25Index, record_text


def bm25_idf(n_docs: int, df: int) -> float:
    """Lucene idf: ln(1 + (N - df + 0.5) / (df + 0.5))."""
    return math.log1p((n_docs - df + 0.5) / (df + 0.5))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ул. Партизански одреди бр. 15а, Скопје", ["partizanski", "odredi", "15a", "skopje"]),
        ("Булевар Илинден", ["bulevar", "ilinden"]),
        ("бул. Св. Климент Охридски", ["sv", "kliment", "ohridski"]),
        ("Улица Јане Сандански 5", ["jane", "sandanski", "5"]),
        ("Ul. Goce Delcev nr. 3", ["goce", "delcev", "nr", "3"]),
        ("ул.Македонија", ["makedonija"]),  # punctuation glues no words together
        ("15/2, бб", ["15", "2", "bb"]),
        ("", []),
        (None, []),
    ],
)
def test_tokenize(raw: str | None, expected: list[str]) -> None:
    assert tokenize(raw) == expected


def test_cyrillic_and_latin_forms_meet() -> None:
    """The Cyrillic name, its official Latin romanization and the plain form normalize equally."""
    assert tokenize("Ѓорче Петров") == tokenize("Gjorče Petrov") == tokenize("Gorce Petrov")
    assert tokenize("Ќосе") == tokenize("Kjose") == tokenize("Ḱose") == tokenize("Kose")
    assert tokenize("Шуто Оризари") == tokenize("Shuto Orizari") == tokenize("Šuto Orizari")
    assert tokenize("Чаир") == tokenize("Chair") == tokenize("Čair")
    assert tokenize("Жданец") == tokenize("Zhdanec") == tokenize("Ždanec")
    assert tokenize("Џамија") == tokenize("Dzhamija")
    assert tokenize("Ѕвезда") == tokenize("Dzvezda")
    assert tokenize("Љубљана Њујорк") == tokenize("Ljubljana Njujork")
    assert tokenize("Kisella Vodë Çair") == tokenize("Kisella Vode Cair")
    assert tokenize("Ǵorče") == tokenize("Gjorče")


def test_homoglyphs_folded_before_transliteration() -> None:
    # Latin c, o, e mixed into a Cyrillic word must not leave stray letters behind.
    assert to_ascii_latin("Cкoпje") == "skopje"
    assert tokenize("Cкoпje") == ["skopje"]
    assert tokenize("Францe") == tokenize("Франце") == ["france"]


def test_cyrillic_s_h_does_not_become_a_digraph() -> None:
    """Cyrillic с+х is "sh" only in Latin spelling; the collapse must not apply to transliterated output."""
    assert to_ascii_latin("сх") == "sh"
    assert tokenize("Схема") == ["shema"]
    assert tokenize("Shema") == ["sema"]


def test_idempotent_on_latin_output() -> None:
    for s in ["Ѓорче Петров", "ул. Партизански одреди 15а", "Rr. Ilindenit nr. 5, Shkup"]:
        once = " ".join(tokenize(s))
        assert " ".join(tokenize(once)) == once


def test_record_text_uses_schema_fields_only() -> None:
    rec = {
        "names": {
            "name": "Рамстор",
            "name:sq": None,
            "name:en": "Ramstore",
            "old_name": None,
            "alt_name": None,
        },
        "street": "Борис Трајковски",
        "housenumber": "15а",
        "settlement": "Скопје",
        "municipality": "Центар",
        "tags": {"secret": "do-not-index"},
        "members": [1, 2],
    }
    text = record_text(rec)
    for part in ("Рамстор", "Ramstore", "Борис Трајковски", "15а", "Скопје", "Центар"):
        assert part in text
    assert "do-not-index" not in text
    assert record_text({}) == ""
    assert record_text({"names": "oops", "street": 5, "housenumber": 12}) == "5 12"


def test_bm25_math_on_toy_corpus() -> None:
    docs = [["a", "b", "b"], ["a", "c"], ["c", "c", "c", "d"]]
    k1, b = 1.2, 0.75
    idx = Bm25Index(docs, k1=k1, b=b)
    n, avgdl = 3, (3 + 2 + 4) / 3

    def expected(term: str, d: int) -> float:
        df = sum(term in doc for doc in docs)
        tf = docs[d].count(term)
        return bm25_idf(n, df) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(docs[d]) / avgdl))

    assert idx.avgdl == pytest.approx(avgdl)
    assert bm25_idf(3, 1) == pytest.approx(math.log(1 + (3 - 1 + 0.5) / (1 + 0.5)))
    s = idx.scores(["a", "b"])
    for d in range(3):
        assert s[d] == pytest.approx(expected("a", d) + expected("b", d))
    # a repeated query token counts twice (query term frequency)
    assert idx.scores(["b", "b"]) == pytest.approx(2 * idx.scores(["b"]))
    # unknown tokens contribute nothing; all-unknown gives zeros
    assert idx.scores(["zzz"]).tolist() == [0.0, 0.0, 0.0]
    assert idx.scores(["b", "zzz"]) == pytest.approx(idx.scores(["b"]))
    # a rarer term has a larger idf
    assert bm25_idf(3, 1) > bm25_idf(3, 2)


def test_bm25_idf_never_negative() -> None:
    assert bm25_idf(10, 10) > 0.0  # Lucene variant, even when every doc has the term


def test_top_k_tie_break_by_row_order() -> None:
    docs = [["x", "y"], ["x", "y"], ["x", "y"], ["x"]]
    idx = Bm25Index(docs)
    assert idx.top_k(["x", "y"], 1)[0][0] == 0
    assert [i for i, _ in idx.top_k(["x", "y"], 3)] == [0, 1, 2]
    assert [i for i, _ in idx.top_k(["x", "y"], 2)] == [0, 1]
    assert idx.top_k(["nothing"], 5) == []
    assert idx.top_k(["x"], 0) == []
    assert Bm25Index([]).top_k(["x"], 1) == []


def test_top_k_matches_full_sort() -> None:
    rng = np.random.default_rng(0)
    vocab = [f"t{i}" for i in range(30)]
    docs = [[str(t) for t in rng.choice(vocab, size=int(rng.integers(1, 8)))] for _ in range(200)]
    idx = Bm25Index(docs)
    q = ["t1", "t2", "t3"]
    s = idx.scores(q)
    ref = sorted(((i, float(s[i])) for i in range(len(docs)) if s[i] > 0), key=lambda p: (-p[1], p[0]))
    assert idx.top_k(q, 10) == ref[:10]


def _synthetic_gazetteer() -> list[dict]:
    def rec(osm_id, name, street, hn, muni, lat, lon, kind="address"):
        return {
            "osm_id": osm_id,
            "kind": kind,
            "names": {"name": name, "name:sq": None, "name:en": None, "old_name": None, "alt_name": None},
            "street": street,
            "housenumber": hn,
            "settlement": "Скопје",
            "municipality": muni,
            "lat": lat,
            "lon": lon,
        }

    return [
        rec("node/1", None, "Партизански одреди", "15", "Карпош", 42.0, 21.40),
        rec("node/2", None, "Партизански одреди", "17", "Центар", 42.1, 21.41),
        rec("node/3", None, "Илинденска", "15", "Карпош", 42.2, 21.42),
        rec("node/4", "Рамстор", None, None, "Карпош", 42.3, 21.43, kind="poi"),
        rec("node/5", None, "Ѓорче Петров", "1", "Ѓорче Петров", 42.4, 21.44),
        rec("node/6", "Македонска Пошта", None, None, "Центар", 42.5, 21.45, kind="poi"),
    ]


def test_exact_address_ranks_its_record_first() -> None:
    gaz = _synthetic_gazetteer()
    m = Bm25Baseline(gaz)
    for i, rec in enumerate(gaz):
        parts = (rec["names"]["name"], rec["street"], rec["housenumber"], rec["municipality"])
        q = " ".join(str(x) for x in parts if x)
        assert m.search(q, 1)[0][0] == i, q


def test_script_and_abbreviation_variants_find_the_record() -> None:
    m = Bm25Baseline(_synthetic_gazetteer())
    assert m.predict("ul. Partizanski odredi br. 17, Skopje")["osm_id"] == "node/2"
    assert m.predict("Ilindenska 15 Karpos")["osm_id"] == "node/3"
    assert m.predict("Gjorche Petrov 1")["osm_id"] == "node/5"
    assert m.predict("РАМСТОР")["osm_id"] == "node/4"
    assert m.predict("Cкoпje Makedonska Posta")["osm_id"] == "node/6"


def test_no_match_returns_none() -> None:
    m = Bm25Baseline(_synthetic_gazetteer())
    assert m.predict("qqqq zzzz") is None
    assert m.predict("") is None
    assert m.predict(None) is None
    assert Bm25Baseline([]).predict("Скопје") is None
