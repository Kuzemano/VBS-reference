"""Field-aware documents (geoloc.retrieval.fields)."""

from __future__ import annotations

import copy

from geoloc.retrieval.fields import FIELD_NAMES, build_documents


def rec(kind="address", name=None, street=None, hn=None, muni="Карпош", settlement="Скопје", **names):
    return {
        "osm_id": f"{kind}/{name or street}/{hn}",
        "kind": kind,
        "names": {"name": name, **names},
        "street": street,
        "housenumber": hn,
        "settlement": settlement,
        "municipality": muni,
        "lat": 42.0,
        "lon": 21.4,
    }


def doc(records, i=0, **kw):
    d = build_documents(records, **kw)
    return {f: d.fields[f][i] for f in FIELD_NAMES}


def test_five_fields_one_per_record() -> None:
    d = build_documents([rec(street="Илинденска", hn="3"), rec("poi", name="Рамстор")])
    assert d.n == 2 and set(d.fields) == set(FIELD_NAMES)
    assert all(len(v) == 2 for v in d.fields.values())


def test_address_name_equal_to_street_and_number_is_cleared() -> None:
    d = doc([rec(name="Илинденска 3", street="Илинденска", hn="3")])
    assert d["name"] == [] and d["street"] == ["ilindenska"] and d["hn"] == ["3"]
    # the same name with a different number is a real name and stays
    d = doc([rec(name="Дом Илинденска", street="Илинденска", hn="3")])
    assert d["name"] == ["dom", "ilindenska"]
    # ... and a missing name is just empty
    assert doc([rec(street="Илинденска", hn="3")])["name"] == []


def test_street_record_moves_name_to_street() -> None:
    d = doc([rec("street", name="Илинденска", street=None)])
    assert d["name"] == [] and d["street"] == ["ilindenska"] and d["hn"] == []


def test_poi_keeps_name_street_and_hn() -> None:
    d = doc([rec("poi", name="ОУ Гоце Делчев", street="Илинденска", hn="12б")])
    assert d["name"] == ["ou", "goce", "delcev"] and d["street"] == ["ilindenska"] and d["hn"] == ["12b"]


def test_unknown_kind_is_treated_as_poi() -> None:
    a = doc([rec("poi", name="Рамстор", street="Илинденска", hn="3")])
    b = doc([rec("weird-kind", name="Рамстор", street="Илинденска", hn="3")])
    c = doc([rec(None, name="Рамстор", street="Илинденска", hn="3")])
    assert a == b == c


def test_integer_housenumber_and_missing_fields_do_not_crash() -> None:
    d = doc([rec(street="Илинденска", hn=12)])
    assert d["hn"] == ["12"]
    bare = [{"osm_id": "x", "lat": 1.0, "lon": 2.0}, {"kind": "address", "names": None, "housenumber": True}]
    out = build_documents(bare)
    assert out.n == 2 and all(
        out.fields[f][i] == [] for f in ("name", "street", "alias", "hn") for i in (0, 1)
    )
    odd = [rec(street=5, hn=[1], muni=7, settlement={"a": 1})]
    odd[0]["names"] = {"name": 5, "old_name": ["x"], "name:sq": "  "}
    assert build_documents(odd).n == 1


def test_non_schema_keys_are_never_indexed() -> None:
    r = rec("poi", name="Рамстор")
    r["tags"] = {"name": "Секретно", "shop": "supermarket"}
    r["members"] = ["way/1"]
    d = doc([r])
    assert "sekretno" not in sum(d.values(), []) and "supermarket" not in sum(d.values(), [])


def test_aliases_are_deduplicated_against_name_street_and_each_other() -> None:
    r = rec(
        "street",
        name="Кујунџиска",
        street="Кујунџиска",
        **{"name:en": "Kujundžiska", "old_name": "Стара чаршија"},
    )
    r["names"]["alt_name"] = "стара чаршија"  # same normalized form as old_name
    d = doc([r])
    assert d["alias"] == ["stara", "carsija"]
    nodedup = doc([r], dedup_alias=False)
    assert nodedup["alias"].count("stara") > 1  # duplicates survive without dedup


def test_street_aliases_join_on_street_and_municipality() -> None:
    street = rec(
        "street", name="Костурски Херои", street="Костурски Херои", muni="Центар", old_name="29. Ноември"
    )
    same = rec(street="Костурски Херои", hn="5", muni="Центар")
    other_muni = rec(street="Костурски Херои", hn="5", muni="Карпош")
    other_street = rec(street="Илинденска", hn="5", muni="Центар")
    d = build_documents([street, same, other_muni, other_street])
    assert d.fields["alias"][1] == ["29", "noemvri"]  # joined
    assert d.fields["alias"][2] == [] and d.fields["alias"][3] == []  # different municipality / street
    assert build_documents([street, same], propagate_street_alias=False).fields["alias"][1] == []


def test_own_aliases_of_an_address_are_kept() -> None:
    d = doc([rec(street="Илинденска", hn="3", **{"name:sq": "Ilindenit"})])
    assert d["alias"] == ["ilindenit"]


def test_place_has_settlement_municipality_and_alias_table_without_duplicates() -> None:
    d = doc([rec(street="Илинденска", hn="3", muni="Центар")])
    assert d["place"][:3] == ["skopje", "centar", "qender"] and "qendra" in d["place"]
    k = doc([rec(street="X", hn="1", muni="Карпош")])
    assert k["place"].count("karpos") == 1 and k["place"][:2] == ["skopje", "karpos"]
    g = doc([rec(street="X", hn="1", muni="Кисела Вода")])
    assert {"kisela", "voda", "kisella", "vode"} <= set(g["place"])


def test_unknown_municipality_gets_no_alias_and_settlement_sq_name_is_added() -> None:
    village = rec("place", name="Драчево", settlement="Драчево", muni="Кисела Вода", **{"name:sq": "Draçevë"})
    addr = rec(street="Х", hn="1", settlement="Драчево", muni="Кисела Вода")
    d = build_documents([village, addr])
    assert "dracevе".replace("е", "e") in d.fields["place"][1]  # name:sq of the settlement's own place record
    nowhere = doc([rec(street="Х", hn="1", muni="Непозната")])
    assert nowhere["place"] == ["skopje", "nepoznata"]


def test_build_is_deterministic_and_does_not_mutate_input() -> None:
    recs = [
        rec("street", name="А", street="А", **{"name:en": "A", "old_name": "Б"}),
        rec(street="А", hn="1"),
        rec("poi", name="Рамстор"),
    ]
    before = copy.deepcopy(recs)
    assert build_documents(recs).fields == build_documents(recs).fields
    assert recs == before
