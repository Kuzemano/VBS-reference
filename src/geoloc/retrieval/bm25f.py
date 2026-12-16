"""BM25F over weighted fields (Robertson et al., 2004), on one scipy CSR matrix.

For a term ``t`` and document ``d`` the field term frequencies are combined *before* saturation::

    tf*(t, d) = sum_f  w_f * tf_f(t, d) / (1 - b + b * len_f(d) / avglen_f)
    weight(t, d) = idf(t) * (k1 + 1) * tf* / (tf* + k1)

so a term that occurs in two fields (a street name that is also in an alias) is saturated once, not once per
field. Summing separate per-field BM25 scores does not have this property and scored much worse in the P4
prototype. ``idf`` is Lucene-style, computed from the number of documents containing the term in *any* field.
A query is a bag of tokens; its score for a document is ``sum_t qtf(t) * weight(t, d)``.

The index is deterministic: the vocabulary is sorted and the matrix is built without any hash ordering.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

import numpy as np
from scipy import sparse

DEFAULT_K1 = 1.2
DEFAULT_B = 0.75


class BM25F:
    """Field-weighted BM25 with one saturation.

    ``fields`` maps a field name to one token list per document (all fields have the same number of
    documents). Fields with weight 0 (or missing from ``weights``) are ignored.
    """

    def __init__(
        self,
        fields: Mapping[str, Sequence[Sequence[str]]],
        weights: Mapping[str, float],
        k1: float = DEFAULT_K1,
        b: float = DEFAULT_B,
    ) -> None:
        used = [f for f in sorted(fields) if weights.get(f, 0.0) != 0.0]
        n_docs = len(next(iter(fields.values()))) if fields else 0
        for f in used:
            if len(fields[f]) != n_docs:
                raise ValueError(f"field {f!r} has {len(fields[f])} documents, expected {n_docs}")
        self.n_docs = n_docs
        self.k1 = k1
        self.b = b
        self.weights = {f: float(weights[f]) for f in used}
        vocab = sorted({t for f in used for doc in fields[f] for t in doc})
        self.vocab: dict[str, int] = {t: i for i, t in enumerate(vocab)}

        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        for f in used:
            docs = fields[f]
            length = np.array([len(d) for d in docs], dtype=np.float64)
            nonempty = length > 0
            avg = float(length[nonempty].mean()) if nonempty.any() else 1.0
            norm = 1.0 - b + b * length / avg
            for j, doc in enumerate(docs):
                for term, tf in Counter(doc).items():
                    rows.append(self.vocab[term])
                    cols.append(j)
                    vals.append(self.weights[f] * tf / norm[j])
        # duplicate (term, doc) entries from different fields are summed by the COO -> CSR conversion
        pseudo = sparse.coo_matrix(
            (np.asarray(vals, dtype=np.float64), (rows, cols)), shape=(len(vocab), n_docs)
        ).tocsr()
        pseudo.eliminate_zeros()
        pseudo.sort_indices()
        df = np.diff(pseudo.indptr).astype(np.float64)
        self.idf = np.log1p((n_docs - df + 0.5) / (df + 0.5))
        data = pseudo.data * (k1 + 1.0) / (pseudo.data + k1) * np.repeat(self.idf, np.diff(pseudo.indptr))
        self.matrix = sparse.csr_matrix((data, pseudo.indices, pseudo.indptr), shape=pseudo.shape)

    @property
    def n_terms(self) -> int:
        return len(self.vocab)

    def query_matrix(self, queries: Sequence[Sequence[str]]) -> sparse.csr_matrix:
        """Sparse (queries x vocabulary) matrix of query term frequencies; unknown tokens are ignored."""
        rows: list[int] = []
        cols: list[int] = []
        vals: list[float] = []
        for i, toks in enumerate(queries):
            for term, c in sorted(Counter(t for t in toks if t in self.vocab).items()):
                rows.append(i)
                cols.append(self.vocab[term])
                vals.append(float(c))
        q = sparse.csr_matrix(
            (np.asarray(vals, dtype=np.float64), (rows, cols)), shape=(len(queries), len(self.vocab))
        )
        q.sort_indices()
        return q

    def score_batch(self, queries: Sequence[Sequence[str]]) -> np.ndarray:
        """Dense (queries x documents) BM25F scores. Row ``i`` depends only on ``queries[i]``."""
        if not queries:
            return np.zeros((0, self.n_docs), dtype=np.float64)
        return np.asarray((self.query_matrix(queries) @ self.matrix).todense(), dtype=np.float64)

    def scores(self, tokens: Sequence[str]) -> np.ndarray:
        """Dense scores of every document for one tokenized query."""
        return self.score_batch([tokens])[0]
