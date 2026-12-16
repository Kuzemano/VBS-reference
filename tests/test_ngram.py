"""Field-max char n-gram TF-IDF."""

from __future__ import annotations

import numpy as np

from geoloc.retrieval.ngram import FieldMaxNGram, ngram_text

TEXTS = {
    "name": ["", "ramstor", "", ""],
    "street": ["partizanski odredi", "", "ilindenska", "makedonska brigada"],
    "alias": ["", "", "ilindenit", ""],
}


def test_ngram_text_drops_numbers_and_joined_tokens() -> None:
    assert ngram_text(["partizanski", "15a", "ulica_14", "14", "skopje"]) == "partizanski skopje"
    assert ngram_text([]) == ""


def test_typo_is_closer_to_the_right_street_than_to_the_others() -> None:
    m = FieldMaxNGram(TEXTS)
    s = m.score_batch(["partizanksi odredi"])[0]  # transposed letters
    assert int(np.argmax(s)) == 0 and s[0] > 0.5 and s[0] > s[3]


def test_document_score_is_the_max_over_fields_not_the_concatenation() -> None:
    m = FieldMaxNGram(TEXTS)
    s = m.score_batch(["ilindenit"])[0]
    assert int(np.argmax(s)) == 2
    assert s[2] > 0.99  # an exact match of the alias field alone scores ~1 although the street field differs
    one = m.score_batch(["ramstor"])[0]
    assert one[1] > 0.99 and one[0] == 0.0


def test_rows_are_independent_and_batch_shape() -> None:
    m = FieldMaxNGram(TEXTS)
    qs = ["ilindenska", "", "ramstor", "xxxx"]
    batch = m.score_batch(qs)
    assert batch.shape == (4, 4) and batch.dtype == np.float32
    for i, q in enumerate(qs):
        np.testing.assert_array_equal(batch[i], m.score_batch([q])[0])
    assert batch[1].sum() == 0 and batch[3].sum() == 0
    assert m.score_batch([]).shape == (0, 4)


def test_deterministic_and_bounded() -> None:
    a, b = FieldMaxNGram(TEXTS), FieldMaxNGram(TEXTS)
    qs = ["partizanski odredi", "ilindenska"]
    np.testing.assert_array_equal(a.score_batch(qs), b.score_batch(qs))
    assert a.score_batch(qs).max() <= 1.0 + 1e-6
