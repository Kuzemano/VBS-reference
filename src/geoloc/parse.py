"""Rule-based query parser (P5, hybrid layer only; ``--mode pure`` never calls it).

``parse_query(text)`` splits a free-text Macedonian address query into the signals the hybrid resolver needs,
without looking at the gazetteer (an optional :class:`PlaceTable` adds settlement names):

``hn``            the house number (:class:`geoloc.geo.HouseNumber`), e.g. ``15``, ``15а``, ``15-а``,
``15/2``,
                  ``бр. 15``, ``бр15``, ``nr. 5``, ``No 5``, ``Илинденска15``; ``None`` when the query has
                  none
``numbers``       every numeric mention with its role (``explicit`` after a marker such as ``бр.``,
``suffixed``
                  ``15а``, ``glued`` to a word, ``bare``, ``name`` when it belongs to a street name such as
                  ``11 Октомври`` / ``50-та``), so that the resolver can drop a number that is part of the
                  chosen street's name
``bb``            the "no number" flag: ``бб``, ``б.б.``, ``б/б``, ``bb``, ``b.b.``, ``без број``
``landmark``      the phrase after до/кај/спроти/зад/покрај/крај/наспроти/близу (and the Latin and Albanian
                  forms pranë/afër/përballë/prapa), up to the next comma; ``prep`` is the preposition
``street_text``   what remains once the house number (with its marker), ``бб``, the landmark phrase, the
                  postcode and phone numbers are removed (place mentions stay: they feed the IR ``place``
                  field)
``ir_text``       the full text with only the I/O-level repairs the analyzer lacks (glued letter+digit,
                  ``70-а`` -> ``70а``, ``ул. 14`` -> ``улица 14``, ``бб`` variants and phone numbers removed)
``street_core``   ``street_text`` without the city words (Скопје, Skopje, Shkup, Македонија): they match every
                  record's ``place`` field and only add noise to a street-only search
``street_name``   ``street_core`` without the municipality and settlement mentions: the street name alone
``municipality``  canonical gazetteer spelling of a mentioned municipality (alias table, any script);
                  ``settlement`` likewise for a village/neighbourhood when a :class:`PlaceTable` is given
``postcode``      a ``10xx`` postcode

Everything here is a regular expression or a fixed table: no ranking, no coordinates.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from geoloc.geo import HouseNumber, parse_housenumber
from geoloc.normalize import MUNICIPALITY_ALIASES, ascii_fold

# ---------------------------------------------------------------------------------------------------
# Tables (all keys are ascii_fold()ed, lower case)
# ---------------------------------------------------------------------------------------------------
# Words that say "number" in front of a house number.
NUMBER_MARKERS: frozenset[str] = frozenset({"br", "broj", "nr", "no", "num", "nomer", "numer", "numri"})
# Landmark prepositions, longest phrases first. Latin transliteration, Cyrillic and Albanian forms fold to
# these.
LANDMARK_PREPS: tuple[tuple[str, ...], ...] = (
    ("vo", "blizina", "na"),
    ("blizina", "na"),
    ("sproti",),
    ("nasproti",),
    ("naspram",),
    ("naspro",),
    ("naspramno",),
    ("pokraj",),
    ("kraj",),
    ("blizu",),
    ("kaj",),
    ("zad",),
    ("do",),
    ("prane",),
    ("afer",),
    ("perballe",),
    ("prapa",),
)
_ORDINAL_END = frozenset({"ti", "ta", "vi", "va", "ri", "ra", "mi", "ma", "mo", "to", "ven", "en", "ot"})
# Month words and other words that make a preceding bare number part of a street name ("11 Октомври").
NAME_NUMBER_WORDS: frozenset[str] = frozenset(
    {
        "januari", "fevruari", "mart", "april", "maj", "juni", "juli", "avgust", "septemvri", "oktomvri",
        "noemvri", "dekemvri", "brigada", "divizija", "korpus",
    }
)  # fmt: skip
# Words that introduce a unit inside a building ("lok. 3", "стан 5", "кат 2"): that number is not the house
# number.
UNIT_MARKERS: frozenset[str] = frozenset(
    {"lok", "lokal", "local", "lokali", "stan", "ap", "apt", "kat", "sprat", "vlez", "kutija", "apartman"}
)
PHONE_MARKERS: frozenset[str] = frozenset(
    {"tel", "tell", "fax", "faks", "phone", "mob", "gsm", "mobil", "telefon"}
)
STREET_TYPE_WORDS: frozenset[str] = frozenset(
    {"ul", "ulica", "rr", "rruga", "bul", "bulevar", "blvd", "bulevardi", "kej", "plostad", "sheshi", "sesi"}
)

# Municipalities: canonical gazetteer name -> spellings. Tokens are matched after ascii_fold.
_MUNI_NAMES: dict[str, tuple[str, ...]] = {
    "Центар": ("Центар", "Centar", "Qendër", "Qendra", "Qender"),
    "Чаир": ("Чаир", "Cair", "Çair", "Çairi"),
    "Карпош": ("Карпош", "Karpos", "Karposh", "Karposhi"),
    "Кисела Вода": ("Кисела Вода", "Kisela Voda", "Kisella Vodë", "Kisela Vodë", "Kisella Voda"),
    "Ѓорче Петров": ("Ѓорче Петров", "Gjorce Petrov", "Gjorçe Petrov", "Gjorçe Petrovi", "Gorce Petrov"),
    "Шуто Оризари": ("Шуто Оризари", "Shuto Orizari", "Shuto Orizarë", "Shutka", "Shutkë", "Shuta"),
    "Гази Баба": ("Гази Баба", "Gazi Baba", "Gazi Babë"),
    "Бутел": ("Бутел", "Butel", "Butelit"),
    "Сарај": ("Сарај", "Saraj", "Sarajit"),
    "Аеродром": ("Аеродром", "Aerodrom", "Aerodromi"),
}
CITY_WORDS: frozenset[str] = frozenset({"skopje", "skup", "shkup", "skoplje"})
_MUNICIPALITY_PREFIX = frozenset({"opstina", "opshtina", "komuna", "op"})


def _fold_tokens(text: str) -> tuple[str, ...]:
    return tuple(t for t in re.split(r"[^a-z0-9]+", ascii_fold(text)) if t)


def _build_muni_table() -> dict[tuple[str, ...], str]:
    table: dict[tuple[str, ...], str] = {}
    for canon, spellings in _MUNI_NAMES.items():
        extra = MUNICIPALITY_ALIASES.get(canon, ())
        for sp in (canon, *spellings, *extra):
            key = _fold_tokens(sp)
            if key:
                table.setdefault(key, canon)
    return table


MUNI_TABLE: dict[tuple[str, ...], str] = _build_muni_table()
_MAX_PLACE_TOKENS = max(len(k) for k in MUNI_TABLE)


@dataclass(frozen=True)
class PlaceTable:
    """Municipality and settlement spellings (folded token tuples -> canonical gazetteer spelling)."""

    municipalities: dict[tuple[str, ...], str] = field(default_factory=lambda: dict(MUNI_TABLE))
    settlements: dict[tuple[str, ...], str] = field(default_factory=dict)

    @classmethod
    def from_records(cls, records: Iterable[dict[str, Any]]) -> PlaceTable:
        """Settlements are the distinct ``settlement`` values of the gazetteer (plus ``name:sq`` of the
        matching place record); the city itself (``Скопје``) is a city word, not a settlement."""
        settle: dict[tuple[str, ...], str] = {}
        sq_of: dict[str, str] = {}
        names: set[str] = set()
        for r in records:
            s = r.get("settlement")
            if isinstance(s, str) and s.strip():
                names.add(s.strip())
            if r.get("kind") == "place":
                nm = r.get("names") or {}
                if (
                    isinstance(nm, dict)
                    and isinstance(nm.get("name"), str)
                    and isinstance(nm.get("name:sq"), str)
                ):
                    sq_of[nm["name"]] = nm["name:sq"]
        for s in sorted(names):
            for variant in (s, sq_of.get(s, "")):
                key = _fold_tokens(variant)
                if key and not (len(key) == 1 and key[0] in CITY_WORDS) and key not in MUNI_TABLE:
                    settle.setdefault(key, s)
        return cls(dict(MUNI_TABLE), settle)


DEFAULT_PLACES = PlaceTable()

# ---------------------------------------------------------------------------------------------------
# Regular expressions
# ---------------------------------------------------------------------------------------------------
_TOKEN = re.compile(r"\d+|[^\W\d_]+")
# "бб" / "bb" must be one token ("б б" with a plain space is not accepted: initials); dotted forms need the
# dot.
_BB_STRICT = re.compile(
    r"(?<![^\W_])(?:бб|bb|б\.\s?б\.?|b\.\s?b\.?|б/б|b/b|без\s+број|bez\s+broj|pa\s+numer)(?![^\W_])",
    re.IGNORECASE,
)
_QUOTES_OPEN = '„«"“'
_SEGMENT_END = re.compile(r"[,;|]")
_POSTCODE = re.compile(r"^10[0-9]{2}$")


@dataclass(frozen=True)
class NumberMention:
    """One numeric token (with its suffix / sub-number) found in the query."""

    value: HouseNumber
    text: str
    start: int
    end: int
    role: str  # explicit | suffixed | glued | bare | name | postcode | phone


@dataclass(frozen=True)
class Mention:
    """A place mention (municipality or settlement)."""

    canonical: str
    start: int
    end: int
    kind: str  # municipality | settlement
    strong: bool  # the mention is a whole comma-separated part, or follows "општина"


@dataclass(frozen=True)
class ParsedQuery:
    text: str
    ir_text: str
    street_text: str
    street_core: str = ""
    street_name: str = ""
    hn: HouseNumber | None = None
    hn_role: str = ""
    numbers: tuple[NumberMention, ...] = ()
    bb: bool = False
    landmark: str | None = None
    prep: str | None = None
    pre_landmark: str = ""
    municipality: str | None = None
    settlement: str | None = None
    postcode: str | None = None
    mentions: tuple[Mention, ...] = ()
    city_mentioned: bool = False

    @property
    def number_candidates(self) -> tuple[NumberMention, ...]:
        """Possible house numbers, most likely first (explicit, suffixed, glued, then bare right to left)."""
        usable = [n for n in self.numbers if n.role in ("explicit", "suffixed", "glued", "bare")]
        rank = {"explicit": 0, "suffixed": 1, "glued": 2, "bare": 3}
        return tuple(sorted(usable, key=lambda n: (rank[n.role], -n.start)))


@dataclass
class _Tok:
    text: str
    fold: str
    start: int
    end: int
    is_num: bool


def _tokens(text: str) -> list[_Tok]:
    return [
        _Tok(m.group(0), ascii_fold(m.group(0)), m.start(), m.end(), m.group(0).isdigit())
        for m in _TOKEN.finditer(text)
    ]


def _gap(text: str, a: _Tok, b: _Tok) -> str:
    return text[a.end : b.start]


def _is_single_letter(t: _Tok) -> bool:
    return (not t.is_num) and len(t.text) == 1


def _find_numbers(text: str, toks: list[_Tok]) -> tuple[list[NumberMention], list[tuple[int, int]]]:
    """Numeric mentions (with roles) and the char spans that are removed with an explicit marker."""
    out: list[NumberMention] = []
    marker_spans: list[tuple[int, int]] = []
    i = 0
    phone_mode = False
    n = len(toks)
    while i < n:
        t = toks[i]
        if not t.is_num:
            phone_mode = t.fold in PHONE_MARKERS
            i += 1
            continue
        prev = toks[i - 1] if i else None
        start, end = t.start, t.end
        # --- phone numbers and zero-led / long digit strings
        plus = text[: t.start].rstrip().endswith("+")
        if phone_mode or plus or t.text.startswith("0") or len(t.text) >= 5:
            j = i
            while (
                j + 1 < n
                and toks[j + 1].is_num
                and re.fullmatch(r"[\s/\-().]*", _gap(text, toks[j], toks[j + 1]))
            ):
                j += 1
            out.append(NumberMention(HouseNumber(1), text[start : toks[j].end], start, toks[j].end, "phone"))
            i = j + 1
            continue
        nxt = toks[i + 1] if i + 1 < n else None
        # --- ordinals "50-та", "20-ти": part of a street name
        if (
            nxt is not None
            and not nxt.is_num
            and nxt.fold in _ORDINAL_END
            and re.fullmatch(r"[-’'`]?", _gap(text, t, nxt))
        ):
            out.append(
                NumberMention(HouseNumber(int(t.text) or 1), text[start : nxt.end], start, nxt.end, "name")
            )
            i += 2
            continue
        # --- "11 Октомври", "13 Ноември": part of a street name
        if (
            nxt is not None
            and not nxt.is_num
            and nxt.fold in NAME_NUMBER_WORDS
            and _gap(text, t, nxt).strip() == ""
        ):
            out.append(NumberMention(HouseNumber(int(t.text) or 1), t.text, start, end, "name"))
            i += 1
            continue
        value = int(t.text)
        if value <= 0:
            i += 1
            continue
        # --- postcode 10xx
        if _POSTCODE.match(t.text):
            out.append(NumberMention(HouseNumber(value), t.text, start, end, "postcode"))
            i += 1
            continue
        suffix = ""
        sub = ""
        role = "bare"
        j = i
        # suffix letter: "15а", "15 а", "15-а", "15/а", "15.а"
        if nxt is not None and _is_single_letter(nxt):
            gap = _gap(text, t, nxt)
            conj = nxt.fold in {"i"} and gap.strip() == "" and gap != ""
            after = toks[i + 2] if i + 2 < n else None
            letter_run_ok = (
                after is None or after.is_num or not after.text.isalpha() or _gap(text, nxt, after) != ""
            )
            if re.fullmatch(r"\s?[-/.]?\s?", gap) and not conj and letter_run_ok:
                suffix = ascii_fold(nxt.text)[:1]
                j = i + 1
                end = nxt.end
                role = "suffixed"
        # sub-number "15/2" (digits after a slash or hyphen)
        after_j = toks[j + 1] if j + 1 < n else None
        if after_j is not None and after_j.is_num and re.fullmatch(r"\s?/\s?", _gap(text, toks[j], after_j)):
            sub = after_j.text
            j += 1
            end = after_j.end
        # marker / glue
        if prev is not None and not prev.is_num:
            gap = _gap(text, prev, t)
            if prev.fold in UNIT_MARKERS and re.fullmatch(r"\s*\.?\s*", gap):
                role = "unit"
                start = prev.start
            elif prev.fold in NUMBER_MARKERS and re.fullmatch(r"\s*\.?\s*", gap):
                role = "explicit"
                start = prev.start
                marker_spans.append((prev.start, end))
            elif gap == "" and role == "bare":
                role = "glued"
        if role in ("bare", "suffixed", "glued"):
            before = text[: t.start].rstrip()
            if before.endswith(("#", "№")):
                role = "explicit"
                start = len(before) - 1
                marker_spans.append((start, end))
        span_start = start if role == "unit" else t.start
        out.append(NumberMention(HouseNumber(value, suffix, sub), text[t.start : end], span_start, end, role))
        i = j + 1
    return out, marker_spans


def _find_landmark(text: str, toks: list[_Tok]) -> tuple[str | None, str | None, tuple[int, int] | None]:
    """``(prep, landmark phrase, span of prep+phrase)`` for the first usable landmark preposition."""
    n = len(toks)
    for i, t in enumerate(toks):
        if t.is_num:
            continue
        for phrase in LANDMARK_PREPS:
            k = len(phrase)
            if i + k > n or tuple(x.fold for x in toks[i : i + k]) != phrase:
                continue
            # not inside quotes (a name such as „Кај Мајка“)
            head = text[: t.start]
            if sum(head.count(q) for q in "„«") > sum(head.count(q) for q in "“»") or head.count('"') % 2:
                continue
            prep_end = toks[i + k - 1].end
            m = _SEGMENT_END.search(text, prep_end)
            seg_end = m.start() if m else len(text)
            phrase_text = text[prep_end:seg_end].strip(" \t.-–—„“\"'«»()")
            if not re.search(r"\w", phrase_text):
                continue
            return text[t.start : prep_end], phrase_text, (t.start, seg_end)
    return None, None, None


def _find_places(text: str, toks: list[_Tok], places: PlaceTable) -> list[Mention]:
    """Longest-match scan of the token sequence against the municipality and settlement tables."""
    out: list[Mention] = []
    n = len(toks)
    max_len = max([_MAX_PLACE_TOKENS, *(len(k) for k in places.settlements)])
    i = 0
    while i < n:
        hit: tuple[int, str, str] | None = None
        for k in range(min(max_len, n - i), 0, -1):
            key = tuple(x.fold for x in toks[i : i + k])
            if key in places.municipalities:
                hit = (k, places.municipalities[key], "municipality")
                break
            if key in places.settlements:
                hit = (k, places.settlements[key], "settlement")
                break
        if hit is None:
            i += 1
            continue
        k, canon, kind = hit
        a, b = toks[i].start, toks[i + k - 1].end
        before = text[:a].rstrip(" ")
        after = text[b:].lstrip(" ")
        seg_start = before == "" or before[-1] in ",;|"
        seg_end = after == "" or after[0] in ",;|"
        prev_fold = toks[i - 1].fold if i else ""
        strong = (
            (seg_start and seg_end) or prev_fold in _MUNICIPALITY_PREFIX or (seg_end and kind == "settlement")
        )
        out.append(Mention(canon, a, b, kind, strong))
        i += k
    return out


def _cut(text: str, spans: Sequence[tuple[int, int]]) -> str:
    """``text`` without the given char spans, whitespace collapsed, dangling separators trimmed."""
    keep: list[str] = []
    pos = 0
    for a, b in sorted(spans):
        if a > pos:
            keep.append(text[pos:a])
        pos = max(pos, b)
    keep.append(text[pos:])
    s = " ".join("".join(keep).split())
    s = re.sub(r"(\s*[,;|]\s*){2,}", ", ", s)
    return s.strip(" ,;|-–—.")


_GLUE_LETTER_DIGIT = re.compile(r"(?<=[^\W\d_])(?=\d)")
_HYPHEN_SUFFIX = re.compile(r"(?<=\d)\s?[-/.]\s?(?=[^\W\d_](?![^\W\d_]))")
_UL_DIGIT = re.compile(r"(?<![^\W_])(?:ул|ul)\.?\s*(?=\d)", re.IGNORECASE)


def ul_digit_rewrite(text: str) -> str:
    """``ул. 10`` / ``ul.10`` -> ``улица 10``: a village street named by its number (``Улица 10``)."""
    return " ".join(_UL_DIGIT.sub("улица ", text).split())


def _ir_text(text: str, bb_spans: Sequence[tuple[int, int]], phone_spans: Sequence[tuple[int, int]]) -> str:
    s = _cut(text, [*bb_spans, *phone_spans])
    s = _GLUE_LETTER_DIGIT.sub(" ", s)
    s = _HYPHEN_SUFFIX.sub("", s)
    s = _UL_DIGIT.sub("улица ", s)
    return " ".join(s.split())


def parse_query(text: str | None, places: PlaceTable = DEFAULT_PLACES) -> ParsedQuery:
    """Parse one query (see the module docstring). Never raises on odd input."""
    if not isinstance(text, str) or not text.strip():
        return ParsedQuery(text="" if not isinstance(text, str) else text, ir_text="", street_text="")
    toks = _tokens(text)
    bb_spans = [m.span() for m in _BB_STRICT.finditer(text)]
    numbers, marker_spans = _find_numbers(text, toks)
    prep, landmark, lm_span = _find_landmark(text, toks)
    mentions = _find_places(text, toks, places)

    # numbers inside the landmark phrase belong to the landmark ("ООУ 11 Октомври"), not to the address
    def inside_landmark(nm: NumberMention) -> bool:
        return lm_span is not None and lm_span[0] <= nm.start < lm_span[1]

    own = [nm for nm in numbers if not inside_landmark(nm)]
    cands = [nm for nm in own if nm.role in ("explicit", "suffixed", "glued", "bare")]
    pick: NumberMention | None = None
    for role in ("explicit", "suffixed", "glued", "bare"):
        group = [nm for nm in cands if nm.role == role]
        if group:
            pick = group[-1]  # street first, number last: the last one wins
            break
    postcode = next((nm.text for nm in own if nm.role == "postcode"), None)

    drop: list[tuple[int, int]] = list(bb_spans)
    drop += [(nm.start, nm.end) for nm in own if nm.role in ("phone", "postcode", "unit")]
    if pick is not None:
        marker = next((s for s in marker_spans if s[1] == pick.end and s[0] <= pick.start), None)
        drop.append(marker if marker is not None else (pick.start, pick.end))
    if lm_span is not None:
        drop.append(lm_span)
    pre = _cut(text, [lm_span]) if lm_span else text

    municipality = next((m.canonical for m in reversed(mentions) if m.kind == "municipality"), None)
    settlement = next((m.canonical for m in reversed(mentions) if m.kind == "settlement"), None)
    city = any(t.fold in CITY_WORDS for t in toks)
    return ParsedQuery(
        text=text,
        ir_text=_ir_text(text, bb_spans, [(nm.start, nm.end) for nm in own if nm.role in ("phone", "unit")]),
        street_text=_cut(text, drop),
        street_core=_cut(text, [*drop, *((t.start, t.end) for t in toks if t.fold in CITY_WORDS)]),
        street_name=_cut(
            text,
            [
                *drop,
                *((t.start, t.end) for t in toks if t.fold in CITY_WORDS),
                *((m.start, m.end) for m in mentions),
            ],
        ),
        hn=pick.value if pick is not None else None,
        hn_role=pick.role if pick is not None else "",
        numbers=tuple(numbers),
        bb=bool(bb_spans),
        landmark=landmark,
        prep=prep,
        pre_landmark=pre,
        municipality=municipality,
        settlement=settlement,
        postcode=postcode,
        mentions=tuple(mentions),
        city_mentioned=city,
    )


__all__ = [
    "DEFAULT_PLACES",
    "MUNI_TABLE",
    "Mention",
    "NumberMention",
    "ParsedQuery",
    "PlaceTable",
    "parse_housenumber",
    "parse_query",
]
