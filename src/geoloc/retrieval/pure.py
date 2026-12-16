"""Pure-IR retriever (P4, milestone M2): BM25F + field-max n-gram TF-IDF, linearly fused.

Pure-phase classification (Predlog.md section 4.2: only the IR component may rank candidates). Every component
here either is an IR scorer or is fixed-table / index-time preparation:

=====================================  ===============================================================
component                              classification
=====================================  ===============================================================
``normalize.analyze`` (tables, regex)  fixed-table normalization and transliteration: allowed helper
``fields.build_documents``             index-time expansion from schema fields (string-equality join of
                                       street aliases, municipality alias table): part of the index
``BM25F``                              IR scorer
``FieldMaxNGram``                      IR scorer (char n-gram TF-IDF cosine)
fusion ``(1-a)*bm/max + a*ng/max``     linear combination of the two IR scores: ranking by the IR component
tie-break by gazetteer row order       deterministic ordering, no information added
=====================================  ===============================================================

Not in this module and not allowed in ``--mode pure``: query slot parsing (number -> hn), landmark resolution,
distance filters or any use of coordinates, hard place filters, interpolation, rapidfuzz re-scoring, a learned
reranker, the ``near`` field (POI names within 150 m).

Tuned constants (``scripts/tune_pure.py`` on train samples only; see ``reports/p4_tuning.md``)::

    DEFAULT_WEIGHTS = name 1, street 1, alias 0.5, hn 2, place 1    BM25F field weights
    DEFAULT_ALPHA   = 0.3                                           weight of the n-gram score in the fusion

The grid's flat region (mean within 0.002 of the best, 10 of 54 configurations) is centred there. Extending
the grid
(n-gram weight 0.4 and 0.5, alias weight 0.25) on the same train samples showed that alpha = 0.3 is the
optimum
(0.4 loses 0.002-0.003) and that alias 0.25 vs 0.5 is flat. The design's prototype values were alias 1,
place 2,
alpha 0.2.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from geoloc.normalize import analyze
from geoloc.retrieval.bm25f import BM25F, DEFAULT_B, DEFAULT_K1
from geoloc.retrieval.fields import Documents, build_documents
from geoloc.retrieval.ngram import FieldMaxNGram, ngram_text

DEFAULT_WEIGHTS: dict[str, float] = {"name": 1.0, "street": 1.0, "alias": 0.5, "hn": 2.0, "place": 1.0}
DEFAULT_ALPHA = 0.3
DEFAULT_K = 50
BATCH_SIZE = 256


log = logging.getLogger(__name__)

# Ablation ladder of reports/p4_retrieval_design.md. D is the production configuration. Weights and alpha
# apply to
# every step (alpha only from D on); A-C exist to show what each ingredient is worth, not as alternatives
# to run.
LADDER: dict[str, dict[str, Any]] = {
    "A": {"dedup_alias": False, "propagate_street_alias": False, "clear_address_name": False, "alpha": 0.0},
    "B": {"dedup_alias": True, "propagate_street_alias": False, "clear_address_name": True, "alpha": 0.0},
    "C": {"dedup_alias": True, "propagate_street_alias": True, "clear_address_name": True, "alpha": 0.0},
    "D": {"dedup_alias": True, "propagate_street_alias": True, "clear_address_name": True},
}


@dataclass(frozen=True)
class Candidate:
    """One retrieved record: its gazetteer row, the fused score and the two component scores."""

    index: int
    score: float
    bm25: float
    ngram: float


def top_k_indices(scores: np.ndarray, k: int) -> np.ndarray:
    """Indices of the ``k`` best strictly positive scores, ordered by score desc then index asc.

    Documents tied with the k-th score are all considered, so the tie-break (gazetteer row order) is exact.
    """
    n = len(scores)
    if n == 0 or k <= 0:
        return np.zeros(0, dtype=np.int64)
    k = min(k, n)
    cand = np.argpartition(-scores, k - 1)[:k]
    kth = scores[cand].min()
    cand = np.flatnonzero(scores > 0.0) if kth <= 0.0 else np.flatnonzero(scores >= kth)
    order = np.lexsort((cand, -scores[cand]))[:k]
    return cand[order]


class PureRetriever:
    """BM25F + n-gram fusion over a gazetteer. Build once, then call :meth:`search_batch`."""

    def __init__(
        self,
        records: Sequence[dict[str, Any]],
        documents: Documents | None = None,
        *,
        weights: Mapping[str, float] | None = None,
        alpha: float = DEFAULT_ALPHA,
        k1: float = DEFAULT_K1,
        b: float = DEFAULT_B,
    ) -> None:
        self.records = records
        self.alpha = alpha
        self.documents = documents if documents is not None else build_documents(records)
        self.bm25 = BM25F(self.documents.fields, DEFAULT_WEIGHTS if weights is None else weights, k1, b)
        self.ngram: FieldMaxNGram | None = None
        if alpha > 0:
            try:
                self.ngram = FieldMaxNGram(
                    {f: self.documents.field_text(f) for f in ("name", "street", "alias")}
                )
            except Exception as exc:  # noqa: BLE001 - degrade to BM25F only, never lose the whole run
                log.warning(
                    "n-gram index could not be built (%s: %s); using BM25F only", type(exc).__name__, exc
                )
                self.ngram = None

    @classmethod
    def build(
        cls,
        records: Sequence[dict[str, Any]],
        *,
        weights: Mapping[str, float] | None = None,
        alpha: float | None = None,
        variant: str = "D",
    ) -> PureRetriever:
        """Index ``records`` (gazetteer rows; only schema fields are read).

        ``variant`` selects a step of :data:`LADDER` (default and production: ``"D"``).
        """
        opts = dict(LADDER[variant])
        step_alpha = opts.pop("alpha", DEFAULT_ALPHA)
        return cls(
            records,
            build_documents(records, **opts),
            weights=weights,
            alpha=step_alpha if alpha is None else alpha,
        )

    # ------------------------------------------------------------------------------------------
    def component_scores(self, texts: Sequence[str | None]) -> tuple[np.ndarray, np.ndarray | None]:
        """Raw (queries x documents) BM25F scores and n-gram scores (``None`` when alpha is 0)."""
        toks = [analyze(t) if isinstance(t, str) else [] for t in texts]
        bm = self.bm25.score_batch(toks)
        ng = None
        if self.ngram is not None:
            try:
                ng = self.ngram.score_batch([ngram_text(t) for t in toks])
            except Exception as exc:  # noqa: BLE001 - degrade this batch to BM25F only
                log.warning(
                    "n-gram scoring failed (%s: %s); BM25F only for this batch", type(exc).__name__, exc
                )
                ng = None
        return bm, ng

    def fuse(self, bm: np.ndarray, ng: np.ndarray | None, alpha: float | None = None) -> np.ndarray:
        """``(1-a)*bm/max(bm) + a*ng/max(ng)`` per query row (a missing maximum contributes 0)."""
        a = self.alpha if alpha is None else alpha
        mb = bm.max(axis=1, keepdims=True) if bm.shape[1] else np.zeros((bm.shape[0], 1))
        fused = np.divide(bm, mb, out=np.zeros_like(bm), where=mb > 0) * (1.0 - a if ng is not None else 1.0)
        if ng is not None:
            mn = ng.max(axis=1, keepdims=True) if ng.shape[1] else np.zeros((ng.shape[0], 1), np.float32)
            ng64 = ng.astype(np.float64)
            mn64 = mn.astype(np.float64)
            fused = fused + a * np.divide(ng64, mn64, out=np.zeros_like(ng64), where=mn64 > 0)
        return fused

    def search_batch(self, texts: Sequence[str | None], k: int = DEFAULT_K) -> list[list[Candidate]]:
        """Top-``k`` candidates per query, best first; an empty list means nothing matched (both maxima 0)."""
        out: list[list[Candidate]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            chunk = texts[start : start + BATCH_SIZE]
            bm, ng = self.component_scores(chunk)
            fused = self.fuse(bm, ng)
            for i in range(len(chunk)):
                idx = top_k_indices(fused[i], k)
                out.append(
                    [
                        Candidate(
                            int(j),
                            float(fused[i, j]),
                            float(bm[i, j]),
                            float(ng[i, j]) if ng is not None else 0.0,
                        )
                        for j in idx
                    ]
                )
        return out

    def predict(self, text: str | None) -> dict[str, Any] | None:
        """Top-1 record for one query, or ``None`` when nothing matched."""
        cands = self.search_batch([text], 1)[0]
        return self.records[cands[0].index] if cands else None
