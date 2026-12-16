"""Templated institution set (ktype ``templated_institution``): 40 queries styled like institution web sites.

Each query points to a real gazetteer record chosen by ``osm_id`` below, and uses that record's actual name,
street and house number; only the formatting (quotes, "Адреса:", abbreviations, upper case, postcode, "с.")
is styled. The texts are generated from the gazetteer, NOT collected from the web, and the key says so.
"""

from __future__ import annotations

import random
import re
from typing import Any

from geoloc.generate.splits import SLICE_TRAIN, assign_slices, derive_seed

Record = dict[str, Any]

SOURCE = "handwritten-style (generated from gazetteer, not collected from the web)"
KTYPE = "templated_institution"

# (osm_id, category). Chosen by hand: records with a name, a street and a sane house number.
HANDMADE_TARGETS: tuple[tuple[str, str], ...] = (
    # held-out municipality (Гази Баба)
    ("way/28220815", "school"),
    ("way/32669909", "school"),
    ("way/38071329", "school"),
    ("way/175097886", "school"),
    ("way/175428047", "school"),
    ("way/175444948", "kindergarten"),
    ("way/175451785", "kindergarten"),
    ("way/1464176679", "kindergarten"),
    ("way/175160535", "municipality"),
    ("node/6883769169", "government"),
    ("way/37996998", "university"),
    ("way/175094125", "university"),
    ("node/12133311526", "bank"),
    ("way/231349625", "social"),
    ("node/12133292422", "health"),
    ("way/234411268", "village"),
    # dev "seen" slice
    ("way/43362987", "school"),
    ("way/174471972", "school"),
    ("way/175912102", "school"),
    ("way/284663616", "kindergarten"),
    ("way/40012337", "government"),
    ("way/902213605", "government"),
    ("way/902213614", "government"),
    ("way/1496318357", "government"),
    ("way/591256132", "utility"),
    ("node/10916578513", "bank"),
    ("way/1367341315", "municipality"),
    ("way/174144804", "culture"),
    ("way/32812963", "culture"),
    ("way/35996507", "culture"),
    ("way/163025976", "culture"),
    ("way/1501605739", "university"),
    ("way/121401144", "embassy"),
    ("way/164191656", "embassy"),
    ("node/13245830203", "social"),
    ("node/12055402979", "post"),
    ("way/1001162494", "health"),
    ("way/739838113", "sport"),
    ("way/223420073", "social"),
    ("way/375546953", "village"),
)

_SCHOOL_PREFIX = re.compile(r"^(ООУ|ОУ|СОУ|СУГС|ОУГС|УДГС)\.?\s+(?P<rest>[^„“\"]+)$")
_STYLES = 7


def _quoted_name(name: str) -> str:
    """School names without quotes get Macedonian quotes: ``ООУ Вера Јоциќ`` -> ``ООУ „Вера Јоциќ“``."""
    m = _SCHOOL_PREFIX.match(name)
    if not m:
        return name
    return f"{name[: m.start('rest')].rstrip()} „{m.group('rest').strip()}“"


def _street_full(street: str) -> str:
    first = street.split()[0].lower()
    return street if first in {"булевар", "улица", "кеј", "плоштад"} else f"ул. {street}"


def _street_abbr(street: str) -> str:
    words = street.split()
    if words[0].lower() == "булевар":
        return "Бул. " + " ".join(words[1:])
    return street if words[0].lower() in {"улица", "кеј", "плоштад"} else f"ул. {street}"


def style_query(rec: Record, style: int, *, category: str) -> str:
    """Render one record in one of seven website-like styles."""
    name = rec["names"]["name"]
    qname = _quoted_name(name)
    street, number = rec["street"], rec["housenumber"]
    village = rec["settlement"] != "Скопје"
    place = f"с. {rec['settlement']}" if village else "Скопје"
    postcode = rec.get("postcode")
    place_pc = f"{postcode} {place}" if postcode and not village else place
    if style == 0:
        return f"{qname}, {_street_full(street)} бр. {number}, {place_pc}"
    if style == 1:
        return f"Адреса: {_street_full(street)} {number}, {place}"
    if style == 2:
        return f"{qname} – {_street_full(street)} бр. {number}, {rec['municipality']}"
    if style == 3:
        return f"{name.upper()}, {_street_abbr(street)} бр.{number}, {place}"
    if style == 4:
        return f"Седиште: {_street_abbr(street)} {number}, {place_pc}"
    if style == 5:
        return f"{qname}, {_street_full(street)} {number}, {rec['municipality']}, {place}"
    return f"адреса: {_street_full(street)} бр. {number} ({qname}), {place}"


def build_handmade(records: list[Record], seed: int) -> tuple[list[Record], list[Record]]:
    """Return ``(queries, keys)`` for the handmade-style set (``KeyError`` for an unknown osm_id)."""
    by_id = {r["osm_id"]: r for r in records}
    slices = assign_slices(records, seed)
    in_train = [osm_id for osm_id, _ in HANDMADE_TARGETS if slices[osm_id] == SLICE_TRAIN]
    if in_train:
        raise ValueError(f"handmade targets must not be train targets: {in_train}")
    queries: list[Record] = []
    keys: list[Record] = []
    for i, (osm_id, category) in enumerate(HANDMADE_TARGETS, start=1):
        rec = by_id[osm_id]
        rng = random.Random(derive_seed(seed, "handmade", osm_id))
        style = rng.randrange(_STYLES)
        qid = f"hm{i:06d}"
        queries.append({"id": qid, "text": style_query(rec, style, category=category)})
        keys.append(
            {
                "id": qid,
                "lat": rec["lat"],
                "lon": rec["lon"],
                "osm_id": osm_id,
                "ktype": KTYPE,
                "category": category,
                "slice": slices[osm_id],
                "municipality": rec["municipality"],
                "settlement": rec["settlement"],
                "source": SOURCE,
            }
        )
    return queries, keys
