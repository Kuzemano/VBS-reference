"""Shared fixtures: a small synthetic gazetteer for the knowledge-graph and hybrid tests."""

from __future__ import annotations

from typing import Any

import pytest


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never see a developer's or the image's run-time settings (mode, backup gazetteer, I/O dirs)."""
    for var in ("GEOLOC_MODE", "GEOLOC_BACKUP_GAZETTEER", "GEOLOC_INPUT", "GEOLOC_OUTPUT"):
        monkeypatch.delenv(var, raising=False)
    # the default backup path exists inside the image; point it at nothing unless a test sets it
    monkeypatch.setenv("GEOLOC_BACKUP_GAZETTEER", "/nonexistent/geoloc-backup-gazetteer.jsonl")


def make_rec(
    osm_id: str,
    kind: str = "address",
    name: str | None = None,
    street: str | None = None,
    hn: str | None = None,
    muni: str = "Центар",
    lat: float = 42.0,
    lon: float = 21.4,
    settlement: str = "Скопје",
    **names: str | None,
) -> dict[str, Any]:
    return {
        "osm_id": osm_id,
        "kind": kind,
        "names": {
            "name": name,
            "name:sq": None,
            "name:en": None,
            "old_name": None,
            "alt_name": None,
            **names,
        },
        "street": street,
        "housenumber": hn,
        "postcode": None,
        "settlement": settlement,
        "municipality": muni,
        "lat": lat,
        "lon": lon,
    }


def synthetic_gazetteer() -> list[dict[str, Any]]:
    """Two streets with numbers, a far look-alike, POIs, a landmark and a village (0.001 deg = 111 m)."""
    recs: list[dict[str, Any]] = []
    # Илинденска: even numbers on the west side, odd on the east, going north (1 step = 0.001 deg of lat =
    # 111 m)
    for n in (2, 4, 8, 10, 14):
        recs.append(
            make_rec(f"node/{100 + n}", street="Илинденска", hn=str(n), lat=42.000 + n * 0.0005, lon=21.4000)
        )
    for n in (1, 3, 9, 11):
        recs.append(
            make_rec(f"node/{200 + n}", street="Илинденска", hn=str(n), lat=42.000 + n * 0.0005, lon=21.4010)
        )
    recs.append(make_rec("node/150", street="Илинденска", hn="8а", lat=42.0042, lon=21.4001))
    recs.append(
        make_rec(
            "way/1",
            kind="street",
            name="Илинденска",
            street="Илинденска",
            lat=42.0035,
            lon=21.4005,
            **{"name:sq": "Ilindenska"},
        )
    )
    # a different street that also has a number 6, far away: must never win for "Илинденска 6"
    recs.append(make_rec("node/301", street="Асномска", hn="6", lat=42.1, lon=21.5, muni="Карпош"))
    recs.append(make_rec("node/302", street="Асномска", hn="12", lat=42.101, lon=21.5, muni="Карпош"))
    recs.append(
        make_rec(
            "way/2", kind="street", name="Асномска", street="Асномска", lat=42.1005, lon=21.5, muni="Карпош"
        )
    )
    # a street that was renamed
    recs.append(
        make_rec(
            "way/3",
            kind="street",
            name="Нова",
            street="Нова",
            lat=42.05,
            lon=21.45,
            **{"old_name": "Стара улица"},
        )
    )
    recs.append(make_rec("node/401", street="Нова", hn="5", lat=42.0502, lon=21.45))
    # landmark and targets (Партизанска: one target next to Рамстор, others 500 m or more away but within
    # one street entity)
    recs.append(make_rec("node/501", kind="poi", name="Рамстор", lat=42.0200, lon=21.4200))
    recs.append(
        make_rec("node/502", kind="poi", name="Аптека Зегин", street="Партизанска", lat=42.0205, lon=21.4205)
    )
    recs.append(make_rec("node/503", street="Партизанска", hn="7", lat=42.0235, lon=21.4235))
    recs.append(
        make_rec("node/504", kind="poi", name="Кафе Бисер", street="Партизанска", lat=42.0265, lon=21.4265)
    )
    recs.append(
        make_rec("way/4", kind="street", name="Партизанска", street="Партизанска", lat=42.025, lon=21.425)
    )
    # a village with a numbered street ("Улица 4")
    recs.append(
        make_rec(
            "node/601",
            street="Улица 4",
            hn="3",
            lat=41.95,
            lon=21.55,
            settlement="Драчево",
            muni="Кисела Вода",
        )
    )
    recs.append(
        make_rec(
            "node/602",
            street="Улица 4",
            hn="9",
            lat=41.951,
            lon=21.55,
            settlement="Драчево",
            muni="Кисела Вода",
        )
    )
    # a street whose records carry no house number at all
    recs.append(make_rec("way/20", kind="street", name="Безброен", street="Безброен", lat=42.3, lon=21.7))
    recs.append(make_rec("node/801", kind="poi", name="Книжара", street="Безброен", lat=42.3008, lon=21.7008))
    recs.append(
        make_rec("node/802", kind="poi", name="Пекара Класје", street="Безброен", lat=42.3004, lon=21.7004)
    )
    # a village and a school with the same name in another municipality (the school must win "ОУ Гоце Делчев")
    recs.append(
        make_rec(
            "node/702",
            kind="place",
            name="Гоце Делчев",
            settlement="Гоце Делчев",
            muni="Гази Баба",
            lat=42.2,
            lon=21.6,
        )
    )
    recs.append(
        make_rec("node/703", kind="poi", name="ОУ Гоце Делчев", muni="Аеродром", lat=41.98, lon=21.46)
    )
    recs.append(
        make_rec(
            "node/700",
            kind="place",
            name="Драчево",
            settlement="Драчево",
            muni="Кисела Вода",
            lat=41.95,
            lon=21.55,
        )
    )
    return recs


@pytest.fixture(scope="session")
def synth() -> list[dict[str, Any]]:
    return synthetic_gazetteer()
