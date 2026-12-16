"""Query drafts and text helpers shared by the K1-K7 builders.

A :class:`Draft` is the structured form of a query (street-type word, street words, "бр.", number, landmark,
place). Builders fill it, K2 perturbs its parts, and ``render`` produces the final text. House numbers are
kept as strings and are never edited by the noise functions.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Any

from geoloc.generate.ambiguity import CITY, CITY_NAME, Scope
from geoloc.normalize import to_latin_official, to_latin_plain

Record = dict[str, Any]

# Albanian names of the ten municipalities (task decision 2, K7).
ALBANIAN_MUNICIPALITY: dict[str, str] = {
    "Аеродром": "Aerodrom",
    "Бутел": "Butel",
    "Гази Баба": "Gazi Babë",
    "Ѓорче Петров": "Gjorçe Petrov",
    "Карпош": "Karposh",
    "Кисела Вода": "Kisella Vodë",
    "Сарај": "Saraj",
    "Центар": "Qendër",
    "Чаир": "Çair",
    "Шуто Оризари": "Shuto Orizarë",
}

# First words that already say what kind of street it is (any script, with or without a dot or a hyphenated
# suffix such as "Улица-5" or "Ul."): no "ул." is put in front of these.
_TYPE_BASES = frozenset(
    {"булевар", "бул", "улица", "ул", "кеј", "плоштад", "пат", "патот", "шеталиште", "населба"}
    | {"ul", "ulica", "bul", "bulevar", "blvd", "bulevardi", "rr", "rruga", "sheshi", "str"}
)
# One-word remainders that are too generic to identify a street after dropping its first word (K2).
GENERIC_REMAINDERS = frozenset({"пат", "глава", "одреди", "трети", "втори", "први", "булевар", "улица"})

# Housenumber that a person would type: 1-4 digits, optional single letter, optional "/N" part.
SANE_HOUSENUMBER = re.compile(r"^\d{1,4}( ?[a-zA-Zа-шА-Ш])?(/\d{1,4})?$")
_TRAILING_NUMBER = re.compile(r"\s-?\s*\d+$")
_LETTER_COUNT = re.compile(r"[^\W\d_]")


def sane_housenumber(value: str | None) -> bool:
    """True for numbers such as ``15``, ``15а``, ``15 А``, ``15/2``; false for ``бб``, ``00``, free text."""
    if not value or not SANE_HOUSENUMBER.match(value):
        return False
    digits = re.match(r"\d+", value)
    return bool(digits) and int(digits.group(0)) >= 1


def sane_street(street: str | None) -> bool:
    """A street name a person could write: not a bare number, no trailing house number, no 'бб'/'лок' text."""
    if not street or len(street) > 50 or not _LETTER_COUNT.search(street):
        return False
    low = street.lower()
    if any(tok in low.split() for tok in ("бб", "лок", "локал", "bb")) or ";" in street:
        return False
    if "ул." in low or "бр." in low or "br." in low:
        return False
    first = low.split()[0]
    # "Тодор Чангов 41" / "Вера Радосављевиќ - 8" carry a house number; "Улица 4", "Кеј 13 Ноември" do not.
    return not (_TRAILING_NUMBER.search(street) and first not in {"улица", "кеј", "булевар"})


def sane_name(name: str | None) -> bool:
    """A POI name usable as query text (length 3-60, has letters, no list separators)."""
    if not name or not 3 <= len(name) <= 60 or ";" in name or "\n" in name:
        return False
    return len(_LETTER_COUNT.findall(name)) >= 3


def is_transit(rec: Record) -> bool:
    """Bus stops and other public-transport platforms: not used as POI targets or landmarks."""
    tags = rec.get("tags") or {}
    return bool(tags.get("highway") or tags.get("public_transport"))


def has_type_prefix(words: list[str], *, albanian: bool = False) -> bool:
    """True if the first word is a street-type word in any script ("Улица-5", "Ul.", "Blvd.", "бул").

    ``albanian`` is accepted for backward compatibility; Cyrillic and Latin type words are both recognised.
    """
    if not words:
        return False
    return re.split(r"[-.\d]", words[0].lower())[0] in _TYPE_BASES


_NUMBER_TOKEN = re.compile(r"^\d+[a-zA-Zа-шА-Ш]?$")


def ends_with_number_token(street: str | None) -> bool:
    """True if the last word of a street name is a number ("Улица 4", "Skupi 5a")."""
    words = (street or "").split()
    return bool(words) and bool(_NUMBER_TOKEN.match(words[-1]))


def generic_remainder(words: list[str]) -> bool:
    """True if ``words`` (what is left of a street name after dropping its first word) is a single token that
    cannot identify a street: stop-listed, 3 letters or fewer, or a bare number."""
    if len(words) != 1:
        return False
    tok = words[0]
    letters = [c for c in tok if c.isalpha()]
    return tok.lower() in GENERIC_REMAINDERS or len(letters) <= 3 or tok.isdigit()


@dataclass
class Draft:
    """Structured query text. ``words`` holds the street (or POI) name words."""

    words: list[str]
    ul: str | None = None
    br: str | None = None
    number: str | None = None
    landmark: str | None = None
    place: str | None = None
    place_sep: str = ", "
    edits: list[str] = field(default_factory=list)

    def render(self) -> str:
        head = " ".join(x for x in [self.ul, *self.words, self.br, self.number] if x)
        segments = [head]
        if self.landmark:
            segments.append(self.landmark)
        if self.place:
            if self.place_sep == " " and not self.landmark:
                segments[-1] += " " + self.place
            else:
                segments.append(self.place)
        return ", ".join(segments)


# -- place mentions --------------------------------------------------------------------------------------

K1_PLACE_WEIGHTS = {
    "city": 0.35,
    "muni": 0.25,
    "settlement": 0.15,
    "postcode": 0.10,
    "none": 0.10,
    "muni_city": 0.05,
}
K2_PLACE_WEIGHTS = {"city": 0.40, "muni": 0.30, "settlement": 0.15, "muni_city": 0.15}
K5_PLACE_WEIGHTS = {"city": 0.40, "muni": 0.25, "settlement": 0.10, "none": 0.25}
K6_PLACE_WEIGHTS = {"city": 0.30, "muni": 0.40, "settlement": 0.20, "none": 0.10}
K4_PLACE_WEIGHTS = {"city": 0.40, "muni": 0.40, "settlement": 0.20}


def weighted_choice[T](rng: random.Random, weights: dict[T, float]) -> T:
    keys = sorted(weights, key=str)  # fixed order, so the same seed gives the same pick
    return rng.choices(keys, weights=[weights[k] for k in keys], k=1)[0]


def choose_place(rec: Record, rng: random.Random, weights: dict[str, float]) -> tuple[str | None, Scope]:
    """Pick how the place is mentioned; returns ``(text or None, scope the text implies)``."""
    kind = weighted_choice(rng, weights)
    muni = rec["municipality"]
    settlement = rec["settlement"]
    if kind == "muni":
        text = muni if rng.random() < 0.85 else f"Општина {muni}"
        return text, Scope("municipality", muni)
    if kind == "muni_city":
        return f"{CITY_NAME}, {muni}", Scope("municipality", muni)
    if kind == "settlement" and settlement != CITY_NAME:
        return settlement, Scope("settlement", settlement)
    if kind == "postcode" and settlement == CITY_NAME and rec.get("postcode"):
        return f"{rec['postcode']} {CITY_NAME}", CITY
    if kind == "none":
        return None, CITY
    return CITY_NAME, CITY


# -- script conversion (K3) ---------------------------------------------------------------------------------

# Cyrillic letters that have a Latin look-alike people type by mistake.
_CYR_TO_LATIN_LOOKALIKE = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "ј": "j", "к": "k",
    "А": "A", "Е": "E", "О": "O", "Р": "P", "С": "C", "Х": "X", "К": "K", "М": "M", "Т": "T", "Н": "H",
}  # fmt: skip


def latinize(text: str, rng: random.Random, scheme: str) -> str:
    """Convert Cyrillic text to Latin. ``scheme``: ``official`` | ``plain`` | ``mixed`` | ``homoglyph``.

    ``mixed`` transliterates each word independently (official, plain, or left Cyrillic, but at least one
    word is converted); ``homoglyph`` keeps Cyrillic words but swaps some look-alike letters for Latin ones
    ("Cкoпje" style).
    """
    if scheme == "official":
        return to_latin_official(text) or text
    if scheme == "plain":
        return to_latin_plain(text) or text
    tokens = text.split(" ")
    if scheme == "homoglyph":
        out = []
        for tok in tokens:
            if any(c in _CYR_TO_LATIN_LOOKALIKE for c in tok) and rng.random() < 0.5:
                tok = "".join(_CYR_TO_LATIN_LOOKALIKE.get(c, c) if rng.random() < 0.6 else c for c in tok)
            out.append(tok)
        return " ".join(out)
    if scheme == "mixed":
        out = [
            tok
            if rng.random() < 0.4
            else (to_latin_official(tok) if rng.random() < 0.5 else to_latin_plain(tok))
            for tok in tokens
        ]
        result = " ".join(t or "" for t in out)
        if result == text:  # nothing converted by chance: convert the first token
            out[0] = to_latin_plain(tokens[0])
            result = " ".join(t or "" for t in out)
        return result
    raise ValueError(f"unknown scheme {scheme!r}")
