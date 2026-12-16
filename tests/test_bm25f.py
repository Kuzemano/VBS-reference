"""BM25F: one saturation over weighted field tfs."""

from __future__ import annotations

import math

import numpy as np
import pytest

from geoloc.retrieval.bm25f import BM25F


def test_term_present_in_two_fields_is_saturated_once() -> None:
    k1, b = 1.2, 0.75
    # doc 0 has "x" in both fields, doc 1 only in "a", doc 2 has neither (so avg lengths are exactly 1)
    fields = {"a": [["x"], ["x"], ["y"]], "b": [["x"], ["y"], ["y"]]}
    m = BM25F(fields, {"a": 1.0, "b": 1.0}, k1=k1, b=b)
    s = m.scores(["x"])
    idf = math.log1p((3 - 2 + 0.5) / (2 + 0.5))
    # avg length per field = 1, length 1 -> norm 1: pseudo tf of doc 0 = 2, of doc 1 = 1
    assert s[0] == pytest.approx(idf * (k1 + 1) * 2 / (2 + k1))
    assert s[1] == pytest.approx(idf * (k1 + 1) * 1 / (1 + k1))
    # summing two per-field BM25 scores would give 2 * idf*(k1+1)/(1+k1), which is larger than the single
    # saturation
    assert s[0] < 2 * s[1]
    assert s[2] == 0.0


def test_field_weights_scale_the_term_frequency() -> None:
    k1 = 1.2
    fields = {"a": [["x"], ["y"]], "b": [["y"], ["x"]]}
    m = BM25F(fields, {"a": 3.0, "b": 1.0}, k1=k1)
    s = m.scores(["x"])
    idf = math.log1p((2 - 2 + 0.5) / (2 + 0.5))  # x occurs in both documents (df = 2)
    assert s[0] == pytest.approx(idf * (k1 + 1) * 3 / (3 + k1))
    assert s[1] == pytest.approx(idf * (k1 + 1) * 1 / (1 + k1))
    assert s[0] > s[1]


def test_zero_weight_field_is_ignored() -> None:
    m = BM25F({"a": [["x"], ["y"]], "b": [["z"], ["z"]]}, {"a": 1.0, "b": 0.0})
    assert "z" not in m.vocab and m.scores(["z"]).sum() == 0.0


def test_length_normalization_prefers_the_shorter_field() -> None:
    m = BM25F({"a": [["x"], ["x", "p", "q", "r"], ["y"]]}, {"a": 1.0})
    s = m.scores(["x"])
    assert s[0] > s[1] > 0 and s[2] == 0


def test_query_term_frequency_and_unknown_tokens() -> None:
    m = BM25F({"a": [["x"], ["y"]]}, {"a": 1.0})
    assert m.scores(["x", "x"])[0] == pytest.approx(2 * m.scores(["x"])[0])
    assert m.scores(["nope"]).sum() == 0 and m.scores([]).sum() == 0


def test_batch_rows_are_independent_of_batch_composition() -> None:
    fields = {"a": [["a", "b"], ["b", "c"], ["c"]], "b": [["d"], ["a"], ["b", "d"]]}
    m = BM25F(fields, {"a": 1.0, "b": 2.0})
    qs = [["a"], ["b", "c"], ["d", "d", "a"], [], ["zz"]]
    batch = m.score_batch(qs)
    assert batch.shape == (5, 3)
    for i, q in enumerate(qs):
        np.testing.assert_array_equal(batch[i], m.scores(q))
    assert m.score_batch([]).shape == (0, 3)


def test_deterministic_and_validates_field_lengths() -> None:
    fields = {"a": [["x", "y"], ["y"]], "b": [["x"], []]}
    a = BM25F(fields, {"a": 1.0, "b": 1.0})
    b = BM25F(fields, {"a": 1.0, "b": 1.0})
    assert a.vocab == b.vocab and (a.matrix != b.matrix).nnz == 0
    with pytest.raises(ValueError, match="documents"):
        BM25F({"a": [["x"]], "b": [["x"], ["y"]]}, {"a": 1.0, "b": 1.0})


def test_empty_index() -> None:
    m = BM25F({"a": []}, {"a": 1.0})
    assert m.n_docs == 0 and m.scores(["x"]).shape == (0,)
