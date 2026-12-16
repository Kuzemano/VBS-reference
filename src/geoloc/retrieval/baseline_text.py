"""Text normalization for the reference baseline (Predlog.md section 4.1).

Lowercase, everything to diacritic-free Latin, drop the street-type words and punctuation. It is a
deliberately lossy, symmetric normalization (applied identically to gazetteer text and queries).
P4 replaces it with the full ``geoloc.normalize`` pipeline; this module exists so the baseline stays
frozen and reproducible as the reference ``b``.
"""

from __future__ import annotations

import re
import unicodedata

from geoloc.normalize import fold_homoglyphs

# Macedonian Cyrillic (plus a few Russian/Serbian letters for robustness) -> diacritic-free Latin.
# The collapsed forms match the Latin digraph collapse below: ш = sh -> s, ч = ch -> c, ж = zh -> z,
# ќ = kj -> k, ѓ = gj -> g, џ = dzh -> dz, ѕ = dz.
CYR_TO_LAT: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "ѓ": "g",
    "е": "e",
    "ж": "z",
    "з": "z",
    "ѕ": "dz",
    "и": "i",
    "ј": "j",
    "к": "k",
    "л": "l",
    "љ": "lj",
    "м": "m",
    "н": "n",
    "њ": "nj",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "ќ": "k",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "c",
    "ч": "c",
    "џ": "dz",
    "ш": "s",
    # robustness: Russian / Serbian letters and the Macedonian "ѝ"
    "ѝ": "i",
    "й": "j",
    "ё": "e",
    "э": "e",
    "ы": "i",
    "ю": "ju",
    "я": "ja",
    "щ": "sc",
    "ъ": "",
    "ь": "",
    "ђ": "dj",
    "ћ": "c",
}
_CYR_TABLE = str.maketrans(CYR_TO_LAT)

# Latin digraphs of the official Macedonian romanization collapse to one letter. "dzh" must come
# before "dz"/"zh"; "dz" itself stays "dz" (the target of both ѕ and џ).
_DIGRAPHS = re.compile(r"dzh|zh|sh|ch|kj|gj")
_DIGRAPH_MAP = {"dzh": "dz", "zh": "z", "sh": "s", "ch": "c", "kj": "k", "gj": "g"}

# Letters that NFD would split but that are not diacritic variants of a base letter we want.
_LATIN_EXTRA = {"đ": "d", "ß": "ss", "ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "ı": "i"}

_NON_ALNUM = re.compile(r"[^a-z0-9]+")

# Street-type words removed from both sides (after transliteration): ул./улица, бул., бр.
STOP_TOKENS: frozenset[str] = frozenset({"ul", "bul", "br", "ulica"})


def _is_cyrillic(ch: str) -> bool:
    return "Ѐ" <= ch <= "ӿ"


def _strip_diacritics(text: str) -> str:
    """Drop combining marks from non-Cyrillic characters (š č ž ć ǵ ḱ ë ç ... -> base letter)."""
    out: list[str] = []
    for ch in text:
        if _is_cyrillic(ch) or ch.isascii():
            out.append(ch)
            continue
        ch = _LATIN_EXTRA.get(ch, ch)
        decomposed = unicodedata.normalize("NFD", ch)
        out.append("".join(c for c in decomposed if not unicodedata.combining(c)))
    return "".join(out)


def to_ascii_latin(text: str | None) -> str:
    """Lowercase diacritic-free Latin form of ``text`` (punctuation untouched except by later steps).

    Order matters: NFC first (so "ѓ" is one code point), homoglyph folding before transliteration
    ("Cкoпje" -> "Скопје" -> "skopje"), diacritic stripping on Latin letters only, Latin digraph
    collapse while Cyrillic letters are still Cyrillic (so "с"+"х" never turns into a "sh" digraph),
    then the Cyrillic table.
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text)
    s = fold_homoglyphs(s) or ""
    s = s.lower()
    s = _strip_diacritics(s)
    s = _DIGRAPHS.sub(lambda m: _DIGRAPH_MAP[m.group(0)], s)
    return s.translate(_CYR_TABLE)


def tokenize(text: str | None) -> list[str]:
    """Normalize and split into tokens; street-type words and punctuation are removed.

    >>> tokenize("ул. Партизански одреди бр. 15а, Скопје")
    ['partizanski', 'odredi', '15a', 'skopje']
    """
    s = _NON_ALNUM.sub(" ", to_ascii_latin(text))
    return [t for t in s.split() if t not in STOP_TOKENS]
