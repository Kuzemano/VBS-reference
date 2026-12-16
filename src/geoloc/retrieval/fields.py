"""Field-aware retrieval documents built from gazetteer records (P4, Pure IR).

One document per record, five token fields, all produced by :func:`geoloc.normalize.analyze` (the same
function that normalizes queries):

``name``    ``names.name``; empty for street records and for addresses whose name merely repeats
            ``street + hn``
``street``  ``street`` (``names.name`` for street records)
``alias``   every other ``names.*`` value plus the aliases (``old_name``, ``name:sq``, ``alt_name``,
            ``name:en``) of the street records that share the record's (normalized street, municipality);
            an alias equal to the name, the street or an earlier alias is dropped
``hn``      the analyzed house number (it may be a string or an int in the gazetteer)
``place``   settlement + municipality + the fixed municipality alias table + ``name:sq`` of the settlement's
            own place record

Only schema fields are read (never ``tags`` / ``members``). A record of unknown ``kind`` is a POI, and any
missing or non-string field is simply empty: building documents never raises on odd input. Index-time
expansion uses schema fields and string equality only (no distances), so it is allowed in the Pure-IR phase.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from geoloc.normalize import MUNICIPALITY_ALIASES, analyze

FIELD_NAMES: tuple[str, ...] = ("name", "street", "alias", "hn", "place")
STREET_KIND = "street"
ADDRESS_KIND = "address"


def _text(value: object) -> str:
    """A string field as text; ints (a numeric house number) are stringified; everything else is empty."""
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return ""


def _names(rec: dict[str, Any]) -> dict[str, str]:
    raw = rec.get("names")
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, str) and v.strip()}


def _key(text: str) -> str:
    """Normalized form of a string, for equality and joins."""
    return " ".join(analyze(text))


@dataclass(frozen=True)
class Documents:
    """Token lists per field, in record order (``fields[f][i]`` belongs to ``records[i]``)."""

    n: int
    fields: dict[str, list[list[str]]]

    def field_text(self, field: str) -> list[str]:
        """Space-joined tokens of a field, one string per document (input of the n-gram index)."""
        return [" ".join(toks) for toks in self.fields[field]]


def _street_alias_table(records: Sequence[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    """(normalized street name, municipality) -> alias strings of the street records with that name."""
    table: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for rec in records:
        if rec.get("kind") != STREET_KIND:
            continue
        names = _names(rec)
        key = _key(names.get("name") or _text(rec.get("street")))
        if not key:
            continue
        slot = table[(key, _text(rec.get("municipality")))]
        for k in sorted(names):
            if k != "name" and _key(names[k]) != key:
                slot.setdefault(_key(names[k]), names[k])
    return {k: [v[nk] for nk in sorted(v)] for k, v in table.items()}


def _settlement_aliases(records: Sequence[dict[str, Any]]) -> dict[str, list[str]]:
    """Normalized settlement -> ``name:sq`` of the place record whose name is that settlement."""
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for rec in records:
        if rec.get("kind") != "place":
            continue
        names = _names(rec)
        name = names.get("name", "")
        sq = names.get("name:sq")
        if name and sq and _key(name) == _key(_text(rec.get("settlement"))):
            out[_key(name)].setdefault(_key(sq), sq)
    return {k: [v[nk] for nk in sorted(v)] for k, v in out.items()}


def build_documents(
    records: Sequence[dict[str, Any]],
    *,
    dedup_alias: bool = True,
    propagate_street_alias: bool = True,
    clear_address_name: bool = True,
) -> Documents:
    """Build the five fields for every record (see the module docstring).

    The keyword switches exist only for the ablation ladder (steps A-C of ``reports/p4_retrieval_design.md``);
    production always uses the defaults (all on).
    """
    street_alias = _street_alias_table(records) if propagate_street_alias else {}
    settle_alias = _settlement_aliases(records)
    muni_alias = {k: [t for a in v for t in analyze(a)] for k, v in MUNICIPALITY_ALIASES.items()}
    fields: dict[str, list[list[str]]] = {f: [] for f in FIELD_NAMES}

    for rec in records:
        kind = rec.get("kind")  # anything but street/address is a POI (place, unknown kinds, None)
        names = _names(rec)
        name = names.get("name", "")
        street = _text(rec.get("street"))
        hn = _text(rec.get("housenumber"))
        municipality = _text(rec.get("municipality"))
        settlement = _text(rec.get("settlement"))

        if kind == STREET_KIND:
            street = street or name
            name = ""
        elif (
            kind == ADDRESS_KIND and clear_address_name and (not name or _key(name) == _key(f"{street} {hn}"))
        ):
            name = ""
        name_key, street_key = _key(name), _key(street)

        aliases = [names[k] for k in sorted(names) if k != "name"]
        if street_key:
            aliases += street_alias.get((street_key, municipality), [])
        seen = {name_key, street_key, ""}
        alias_tokens: list[str] = []
        for a in aliases:
            ak = _key(a)
            if ak and (not dedup_alias or ak not in seen):
                seen.add(ak)
                alias_tokens += ak.split(" ")

        place: list[str] = []
        for tok in [
            *analyze(settlement),
            *analyze(municipality),
            *muni_alias.get(municipality, []),
            *(t for a in settle_alias.get(_key(settlement), []) for t in analyze(a)),
        ]:
            if tok not in place:
                place.append(tok)

        fields["name"].append(analyze(name))
        fields["street"].append(analyze(street))
        fields["alias"].append(alias_tokens)
        fields["hn"].append(analyze(hn))
        fields["place"].append(place)
    return Documents(n=len(records), fields=fields)
