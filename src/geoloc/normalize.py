"""Text normalization helpers. Dependency-free (stdlib only).

Layers:

* :func:`fold_homoglyphs`: mixed-script homoglyph folding (P1).
* :func:`to_latin_official` / :func:`to_latin_plain`: Cyrillic -> Latin transliteration (P2, used by the
generator).
* :func:`ascii_fold` and :func:`analyze`: the retrieval normalization (P4). ``analyze`` is applied
identically to
  gazetteer fields and to queries; it is lossy on purpose (it drops structural tokens) but always symmetric.
  Everything in it is a fixed table or a regular expression, so it is allowed in the Pure-IR phase.
"""

from __future__ import annotations

import functools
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


# ---------------------------------------------------------------------------------------------------
# Retrieval normalization (P4): ascii_fold + analyze
# ---------------------------------------------------------------------------------------------------
# Macedonian Cyrillic (plus a few Russian/Serbian letters for robustness) -> diacritic-free Latin. It matches
# the Latin digraph collapse in ``_DIGRAPHS`` below: ш = sh -> s, ч = ch -> c, ж = zh -> z, ќ = kj -> k,
# ѓ = gj -> g, џ = dzh -> dz, ѕ = dz. (``retrieval/baseline_text.py`` keeps its own frozen copy.)
CYR_TO_ASCII: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ѓ": "g", "е": "e", "ж": "z", "з": "z",
    "ѕ": "dz", "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "ќ": "k", "у": "u", "ф": "f", "х": "h",
    "ц": "c", "ч": "c", "џ": "dz", "ш": "s",
    "ѝ": "i", "й": "j", "ё": "e", "э": "e", "ы": "i", "ю": "ju", "я": "ja", "щ": "sc", "ъ": "",
    "ь": "", "ђ": "dj", "ћ": "c",
}  # fmt: skip
_CYR_ASCII_TABLE = str.maketrans(CYR_TO_ASCII)
# "dzh" must come before "dz"/"zh"; "dz" itself stays "dz" (the target of both ѕ and џ).
_DIGRAPHS = re.compile(r"dzh|zh|sh|ch|kj|gj")
_DIGRAPH_MAP = {"dzh": "dz", "zh": "z", "sh": "s", "ch": "c", "kj": "k", "gj": "g"}
# Latin letters that NFD would not reduce to a base letter.
_LATIN_EXTRA = {"đ": "d", "ß": "ss", "ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "ı": "i"}


def _strip_non_cyrillic_marks(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ch.isascii() or "Ѐ" <= ch <= "ӿ":
            out.append(ch)
            continue
        ch = _LATIN_EXTRA.get(ch, ch)
        out.append("".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c)))
    return "".join(out)


def ascii_fold(text: str | None) -> str:
    """Lowercase, diacritic-free Latin form of ``text``; punctuation and digits are untouched.

    Order matters: NFC first (so "ѓ" is one code point), homoglyph folding before transliteration
    ("Cкoпje" -> "Скопје" -> "skopje"), diacritic stripping on Latin letters only, Latin digraph collapse
    while Cyrillic is still Cyrillic (so "с"+"х" never turns into a "sh" digraph), then the Cyrillic table.
    The Cyrillic official (``zh``) and plain (``z``) romanizations, Albanian letters and the original all map
    to the same string.

    >>> ascii_fold("Шуто Оризари") == ascii_fold("Shuto Orizari")
    True
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text)
    s = fold_homoglyphs(s) or ""
    s = _strip_non_cyrillic_marks(s.lower())
    s = _DIGRAPHS.sub(lambda m: _DIGRAPH_MAP[m.group(0)], s)
    return s.translate(_CYR_ASCII_TABLE)


# Tokens that carry no location information; deleted from gazetteer fields and queries alike (post
# ascii_fold).
STRUCTURAL_DROP: frozenset[str] = frozenset(
    {
        # street-type words: ул./улица, Rr./Rruga
        "ul", "ulica", "rr", "rruga",
        # "number": бр./број, Nr.
        "br", "broj", "nr", "no",
        # "municipality"
        "opstina", "komuna",
        # prepositions of K5 landmark phrases (до/кај/спроти/зад) and their Albanian counterparts
        "do", "kaj", "sproti", "zad", "prane", "afer", "perballe", "prapa", "te",
        # prefixes of the real-world style "Адреса: ...", "Седиште: ..."
        "adresa", "sediste",
        # "no number" marker; keeping it as a token costs K5 0.014 on the prototype
        "bb",
    }
)  # fmt: skip
# Tokens mapped to one canonical form (kept, unlike STRUCTURAL_DROP).
CANONICAL_TOKENS: dict[str, str] = {
    "bul": "bulevar",
    "blvd": "bulevar",
    "bulv": "bulevar",
    "bulevard": "bulevar",
    "bulevardi": "bulevar",
    "shkup": "skopje",
    "skup": "skopje",
    "kej": "kej",
    "kei": "kej",
    "ploshtad": "plostad",
    "sesi": "plostad",  # Albanian "sheshi" after the sh -> s collapse
}

# Municipality (gazetteer spelling) -> extra spellings that people use (Latin, Albanian). Added to the
# ``place``
# field of every record of that municipality (index time, no distance involved).
MUNICIPALITY_ALIASES: dict[str, tuple[str, ...]] = {
    "Центар": ("Qendër", "Qendra"),
    "Чаир": ("Çair", "Çairi"),
    "Карпош": ("Karposh", "Karposhi"),
    "Кисела Вода": ("Kisella Vodë", "Kisela Vodë", "Kisella Voda"),
    "Ѓорче Петров": ("Gjorçe Petrov", "Gjorçe Petrovi", "Gjorce Petrov"),
    "Шуто Оризари": ("Shuto Orizarë", "Shutka", "Shutkë"),
    "Гази Баба": ("Gazi Babë", "Gazi Baba"),
    "Бутел": ("Butel", "Butelit"),
    "Сарај": ("Saraj", "Sarajit"),
    "Аеродром": ("Aerodrom", "Aerodromi"),
}

# "15 а" / "15а" -> "15a": a number glued to a lone trailing letter (applied after ascii_fold).
_NUMBER_SUFFIX = re.compile(r"(?<![a-z0-9])(\d+)\s*([a-z])(?![a-z0-9])")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_NUMERIC_TOKEN = re.compile(r"\d+[a-z]?")
_ULICA = "ulica"


def _analyze_tuple(text: str) -> tuple[str, ...]:
    s = _NUMBER_SUFFIX.sub(r"\1\2", ascii_fold(text))
    raw = [t for t in _NON_ALNUM.split(s) if t]
    out: list[str] = []
    for i, t in enumerate(raw):
        if t in STRUCTURAL_DROP:
            # "улица 14" is a street *named* by its number; keep a joined token as well (village streets).
            if t == _ULICA and i + 1 < len(raw) and _NUMERIC_TOKEN.fullmatch(raw[i + 1]):
                out.append(f"{_ULICA}_{raw[i + 1]}")
            continue
        out.append(CANONICAL_TOKENS.get(t, t))
    return tuple(out)


_analyze_cached = functools.lru_cache(maxsize=1 << 16)(_analyze_tuple)


def analyze(text: str | None) -> list[str]:
    """Tokens of ``text`` for retrieval, identical for gazetteer fields and queries.

    ascii_fold; ``15 а`` -> ``15a``; split on non-alphanumerics; structural tokens (:data:`STRUCTURAL_DROP`)
    deleted; ``bul/blvd`` -> ``bulevar``, ``shkup`` -> ``skopje``; ``улица 14`` also emits ``ulica_14``.

    >>> analyze("ул. Партизански одреди бр. 15 а, Скопје")
    ['partizanski', 'odredi', '15a', 'skopje']
    """
    if not text or not isinstance(text, str):
        return []
    return list(_analyze_cached(text))
