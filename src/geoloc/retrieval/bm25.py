"""Reference baseline (Predlog.md section 4.1): BM25 over each record's concatenated text, top-1 answer.

The index is a (terms x docs) scipy CSR matrix holding the final BM25 weight of every (term, doc)
pair, so scoring a query is one sparse row-slice and a dense matrix-vector product, with no
per-document Python loop. Everything is deterministic: the vocabulary is sorted, ties are broken by
gazetteer row order.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import numpy as np
from scipy import sparse

from geoloc.retrieval.baseline_text import tokenize

# Gazetteer string fields concatenated into a record's text, besides every value of ``names``.
TEXT_FIELDS: tuple[str, ...] = ("street", "housenumber", "settlement", "municipality")


def record_text(rec: dict[str, Any]) -> str:
    """Concatenate names.* (all values), street, housenumber, settlement and municipality.

    Only schema fields are read (never ``tags`` / ``members``). Non-string values are ignored,
    except that a numeric house number is stringified.
    """
    parts: list[str] = []
    names = rec.get("names")
    if isinstance(names, dict):
        parts.extend(v for _, v in sorted(names.items()) if isinstance(v, str))
    for key in TEXT_FIELDS:
        v = rec.get(key)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, int) and not isinstance(v, bool):
            parts.append(str(v))
    return " ".join(p for p in parts if p)


class Bm25Index:
    """Okapi BM25 (Lucene-style non-negative idf) over pre-tokenized documents.

    ``score(q) = sum_t qtf(t) * idf(t) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / avgdl))``
    """

    def __init__(self, docs: Sequence[Sequence[str]], k1: float = 1.2, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.n_docs = len(docs)
        vocab = sorted({t for d in docs for t in d})
        self.vocab: dict[str, int] = {t: i for i, t in enumerate(vocab)}
        rows: list[int] = []
        cols: list[int] = []
        tfs: list[float] = []
        doc_len = np.zeros(self.n_docs, dtype=np.float64)
        for j, d in enumerate(docs):
            doc_len[j] = len(d)
            for term, tf in sorted(Counter(d).items()):
                rows.append(self.vocab[term])
                cols.append(j)
                tfs.append(float(tf))
        n_terms = len(vocab)
        self.avgdl = float(doc_len.mean()) if self.n_docs and doc_len.sum() > 0 else 1.0
        tf = sparse.csr_matrix((tfs, (rows, cols)), shape=(n_terms, self.n_docs), dtype=np.float64)
        df = np.diff(tf.indptr).astype(np.float64)  # docs containing each term
        self.idf = np.log1p((self.n_docs - df + 0.5) / (df + 0.5))
        # Turn tf into the final weight in place: idf(t) * tf*(k1+1) / (tf + k1*(1-b+b*dl/avgdl)).
        norm = k1 * (1.0 - b + b * doc_len / self.avgdl)
        data = tf.data
        data = data * (k1 + 1.0) / (data + norm[tf.indices])
        data = data * np.repeat(self.idf, np.diff(tf.indptr))
        self.weights = sparse.csr_matrix((data, tf.indices, tf.indptr), shape=tf.shape)

    @property
    def n_terms(self) -> int:
        return len(self.vocab)

    def scores(self, query_tokens: Iterable[str]) -> np.ndarray:
        """Dense BM25 score of every document (zeros if no query token is in the vocabulary)."""
        counts = Counter(t for t in query_tokens if t in self.vocab)
        out = np.zeros(self.n_docs, dtype=np.float64)
        if not counts:
            return out
        terms = sorted(counts)
        ids = np.fromiter((self.vocab[t] for t in terms), dtype=np.int64, count=len(terms))
        qtf = np.fromiter((counts[t] for t in terms), dtype=np.float64, count=len(terms))
        return np.asarray(self.weights[ids].T.dot(qtf)).ravel()

    def top_k(self, query_tokens: Iterable[str], k: int = 1) -> list[tuple[int, float]]:
        """Top-``k`` (doc index, score) with score > 0, ordered by score desc then doc index asc."""
        if self.n_docs == 0 or k <= 0:
            return []
        s = self.scores(query_tokens)
        best = float(s.max())
        if best <= 0.0:
            return []
        if k == 1:
            i = int(np.argmax(s))  # argmax returns the first (lowest-index) maximum
            return [(i, float(s[i]))]
        k = min(k, self.n_docs)
        cand = np.argpartition(-s, k - 1)[:k]
        # Include every doc tied with the k-th score, so the index tie-break is exact.
        kth = s[cand].min()
        cand = np.flatnonzero((s >= kth) & (s > 0.0))
        order = np.lexsort((cand, -s[cand]))[:k]
        return [(int(cand[i]), float(s[cand[i]])) for i in order]


class Bm25Baseline:
    """Reference baseline: BM25 over concatenated record text; answer = top-1 record's coordinates."""

    def __init__(
        self,
        records: Sequence[dict[str, Any]],
        *,
        k1: float = 1.2,
        b: float = 0.75,
        tokenizer: Callable[[str | None], list[str]] = tokenize,
    ) -> None:
        self.records = records
        self.tokenizer = tokenizer
        self.index = Bm25Index([tokenizer(record_text(r)) for r in records], k1=k1, b=b)

    def search(self, text: str | None, k: int = 1) -> list[tuple[int, float]]:
        return self.index.top_k(self.tokenizer(text), k)

    def predict(self, text: str | None) -> dict[str, Any] | None:
        """Top-1 gazetteer record for ``text``, or ``None`` when no query token matches any record."""
        hits = self.search(text, 1)
        return self.records[hits[0][0]] if hits else None


def bm25_idf(n_docs: int, df: int) -> float:
    """Lucene idf, exposed for tests: ln(1 + (N - df + 0.5) / (df + 0.5))."""
    return math.log1p((n_docs - df + 0.5) / (df + 0.5))
