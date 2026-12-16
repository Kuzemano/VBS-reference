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


# ---------------------------------------------------------------------------------------------------
# Cyrillic -> Latin transliteration (P2). Stdlib only; reused by P4. Two schemes (Predlog.md 3.2 rule 1).
# ---------------------------------------------------------------------------------------------------

# Official Latin scheme (Macedonian romanization): digraphs for the letters without a Latin counterpart.
_LATIN_OFFICIAL: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ѓ": "gj", "е": "e", "ж": "zh", "з": "z",
    "ѕ": "dz", "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "ќ": "kj", "у": "u", "ф": "f", "х": "h",
    "ц": "c", "ч": "ch", "џ": "dzh", "ш": "sh",
}  # fmt: skip
# Diacritic-free scheme as typed on a keyboard without diacritics: one ASCII letter where people drop the
# hacek/acute (ж->z, ш->s, ч->c, ќ->k, ѓ->g); lj/nj/dz are kept as digraphs, dzh collapses to dz.
_LATIN_PLAIN: dict[str, str] = {
    **_LATIN_OFFICIAL,
    "ѓ": "g",
    "ж": "z",
    "ќ": "k",
    "ч": "c",
    "џ": "dz",
    "ш": "s",
}


def _strip_diacritics_char(ch: str) -> str:
    decomposed = unicodedata.normalize("NFKD", ch)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped or ch


def strip_diacritics(text: str) -> str:
    """Remove combining marks from Latin text (``Çair`` -> ``Cair``). Cyrillic is untouched."""
    return "".join(ch if is_cyrillic_letter(ch) else _strip_diacritics_char(ch) for ch in text)


def _transliterate(text: str, table: dict[str, str], *, strip_other: bool) -> str:
    out: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        low = ch.lower()
        mapped = table.get(low) if is_cyrillic_letter(ch) else None
        if mapped is None:
            out.append(_strip_diacritics_char(ch) if strip_other and not is_cyrillic_letter(ch) else ch)
            continue
        if ch == low:
            out.append(mapped)
        elif len(mapped) == 1:
            out.append(mapped.upper())
        else:
            nxt = text[i + 1] if i + 1 < n else ""
            # "Ж" inside an all-caps word ("ЖЕЛЕЗАРА") -> "ZH"; at the start of a normal word -> "Zh".
            out.append(mapped.upper() if nxt.isalpha() and nxt.isupper() else mapped.capitalize())
    return "".join(out)


def to_latin_official(text: str | None) -> str | None:
    """Official Latin transliteration: ж->zh, ш->sh, ч->ch, ќ->kj, ѓ->gj, џ->dzh, ѕ->dz, љ->lj, њ->nj.

    Only Cyrillic letters change; digits, punctuation and Latin letters are preserved. Case is kept
    ("Ш" -> "Sh", "ШУТО" -> "SHUTO").

    >>> to_latin_official("Ѓорче Петров")
    'Gjorche Petrov'
    """
    if not text:
        return text
    return _transliterate(text, _LATIN_OFFICIAL, strip_other=False)


def to_latin_plain(text: str | None) -> str | None:
    """Diacritic-free Latin: ш->s, ч->c, ж->z, ќ->k, ѓ->g, џ->dz, ѕ->dz (lj and nj are kept).

    Latin letters with diacritics are also reduced to ASCII (``ë`` -> ``e``), so the result of this function
    is a symmetric matching key for Cyrillic, official-Latin and Albanian text.

    >>> to_latin_plain("Шуто Оризари")
    'Suto Orizari'
    """
    if not text:
        return text
    return _transliterate(text, _LATIN_PLAIN, strip_other=True)
