"""Text normalization helpers. Dependency-free (stdlib only).

P1 provides only mixed-script homoglyph folding. P4 extends this module with transliteration and
abbreviation handling; it must apply the same functions to gazetteer and queries.
"""

from __future__ import annotations

import re
import unicodedata

# Latin letter -> visually identical Cyrillic letter (Macedonian alphabet). The set is the one fixed in
# reports/p1_extraction_design.md section 5.
HOMOGLYPHS: dict[str, str] = {
    "A": "А",
    "a": "а",
    "B": "В",
    "C": "С",
    "c": "с",
    "E": "Е",
    "e": "е",
    "H": "Н",
    "J": "Ј",
    "j": "ј",
    "K": "К",
    "k": "к",
    "M": "М",
    "O": "О",
    "o": "о",
    "P": "Р",
    "p": "р",
    "T": "Т",
    "X": "Х",
    "x": "х",
    "Y": "У",
    "y": "у",
    "S": "Ѕ",
    "s": "ѕ",
}
_TABLE = str.maketrans(HOMOGLYPHS)
# A maximal run of letters (any script). Digits, "_", punctuation and whitespace all end a run, so
# "ул.Skopska" is two runs and the Latin word is never touched by its Cyrillic neighbour.
_LETTER_RUN = re.compile(r"[^\W\d_]+")


def is_cyrillic_letter(ch: str) -> bool:
    """True for a letter in the Cyrillic block (U+0400-U+04FF)."""
    return "Ѐ" <= ch <= "ӿ" and ch.isalpha()


def is_latin_letter(ch: str) -> bool:
    """True for any letter whose Unicode name is LATIN ... (ASCII letters and diacritic forms)."""
    return ch.isalpha() and unicodedata.name(ch, "").startswith("LATIN")


def _fold_run(match: re.Match[str]) -> str:
    token = match.group(0)
    has_cyr = False
    for ch in token:
        if is_cyrillic_letter(ch):
            has_cyr = True
        elif is_latin_letter(ch) and ch not in HOMOGLYPHS:
            return token  # a real Latin letter (h, d, z, n, ...): the token is Latin or genuinely mixed
    if not has_cyr:
        return token
    return token.translate(_TABLE)


def fold_homoglyphs(text: str | None) -> str | None:
    """Map Latin look-alike letters to Cyrillic inside tokens that are otherwise Cyrillic.

    Per maximal run of letters (so punctuation, digits and whitespace separate words): if the run contains
    at least one Cyrillic letter and every one of its Latin letters is in :data:`HOMOGLYPHS`, those letters
    are replaced. Everything that is not a letter is preserved exactly. ``None`` and ``""`` are returned
    unchanged. The function is idempotent and is applied identically to gazetteer fields and queries.

    >>> fold_homoglyphs("Cкoпje")
    'Скопје'
    >>> fold_homoglyphs("Shkup")
    'Shkup'
    """
    if not text:
        return text
    return _LETTER_RUN.sub(_fold_run, text)
