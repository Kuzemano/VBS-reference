"""Field-max character n-gram TF-IDF cosine (P4, Pure IR).

One TF-IDF space (``char_wb`` 3-4-grams, sublinear tf, L2 normalized) is fitted on all name/street/alias
strings. Each field gets its own document matrix; a document's score for a query is the **maximum** cosine
over its fields. Matching one field well (a POI's name, a street) is therefore not diluted by the other
fields, which is what happens with a concatenated text. This is the typo-tolerant half of the fusion:
a misspelled word still shares most of its 3-4-grams with the right word.

Queries use their alphabetic tokens only (numbers are the business of the BM25F ``hn`` field). Everything
here is deterministic: ``TfidfVectorizer`` sorts its vocabulary, nothing is sampled, no network is involved.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer

NGRAM_FIELDS: tuple[str, ...] = ("name", "street", "alias")
NGRAM_RANGE: tuple[int, int] = (3, 4)


def ngram_text(tokens: Sequence[str]) -> str:
    """Query text for the n-gram scorer: tokens without digits (numbers, ``ulica_14``) joined by spaces."""
    return " ".join(t for t in tokens if not any(c.isdigit() for c in t))


class FieldMaxNGram:
    """``texts[field][i]`` is the space-joined token string of field ``field`` of document ``i``."""

    def __init__(
        self,
        texts: dict[str, Sequence[str]],
        fields: Sequence[str] = NGRAM_FIELDS,
        ngram_range: tuple[int, int] = NGRAM_RANGE,
    ) -> None:
        self.fields = tuple(fields)
        self.n_docs = len(texts[self.fields[0]]) if self.fields else 0
        self.vectorizer = TfidfVectorizer(
            analyzer="char_wb", ngram_range=ngram_range, sublinear_tf=True, dtype=np.float32
        )
        self.vectorizer.fit([t for f in self.fields for t in texts[f]])
        # (features x documents) per field, so that scores = (queries x features) @ matrix
        self.matrices = [self.vectorizer.transform(list(texts[f])).T.tocsr() for f in self.fields]

    def score_batch(self, query_texts: Sequence[str]) -> np.ndarray:
        """Dense (queries x documents) float32 max-field cosine; each row depends on its own query only."""
        if not len(query_texts):
            return np.zeros((0, self.n_docs), dtype=np.float32)
        q = self.vectorizer.transform(list(query_texts))
        if not sparse.isspmatrix_csr(q):
            q = q.tocsr()
        best = np.zeros((len(query_texts), self.n_docs), dtype=np.float32)
        for m in self.matrices:
            np.maximum(best, np.asarray((q @ m).todense(), dtype=np.float32), out=best)
        return best
