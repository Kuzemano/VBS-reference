"""Text normalization for the reference baseline (Predlog.md section 4.1).

The baseline shares the retrieval normalization ``geoloc.normalize.ascii_fold`` (lowercase, diacritic-free
Latin, symmetric for gazetteer text and queries) and only adds its own tokenizer: punctuation and the
street-type words are dropped. Changing ``ascii_fold`` therefore changes the reference; the golden
predictions of ``--mode baseline`` guard against that.
"""

from __future__ import annotations

import re

from geoloc.normalize import ascii_fold

to_ascii_latin = ascii_fold

_NON_ALNUM = re.compile(r"[^a-z0-9]+")

# Street-type words removed from both sides (after transliteration): ул./улица, бул., бр.
STOP_TOKENS: frozenset[str] = frozenset({"ul", "bul", "br", "ulica"})


def tokenize(text: str | None) -> list[str]:
    """Normalize and split into tokens; street-type words and punctuation are removed.

    >>> tokenize("ул. Партизански одреди бр. 15а, Скопје")
    ['partizanski', 'odredi', '15a', 'skopje']
    """
    s = _NON_ALNUM.sub(" ", ascii_fold(text))
    return [t for t in s.split() if t not in STOP_TOKENS]
