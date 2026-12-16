"""Rule-based query parser (P5): house numbers, бб, landmarks, places, postcodes, street remainder."""

from __future__ import annotations

import pytest

from geoloc.geo import HouseNumber
from geoloc.parse import PlaceTable, parse_query


@pytest.mark.parametrize(
    ("text", "hn", "role"),
    [
        ("Илинденска 15", HouseNumber(15), "bare"),
        ("Илинденска 15а", HouseNumber(15, "a"), "suffixed"),
        ("Илинденска 15 а", HouseNumber(15, "a"), "suffixed"),
        ("Илинденска 15-а", HouseNumber(15, "a"), "suffixed"),
        ("Ilindenska 15 B", HouseNumber(15, "b"), "suffixed"),
        ("Илинденска 15/2", HouseNumber(15, "", "2"), "bare"),
        ("Илинденска бр. 15", HouseNumber(15), "explicit"),
        ("Илинденска бр15", HouseNumber(15), "explicit"),
        ("Илинденска број 15", HouseNumber(15), "explicit"),
        ("Rruga Ilindeni nr. 5, Shkup", HouseNumber(5), "explicit"),
        ("Ilindenska No 5", HouseNumber(5), "explicit"),
        ("Ilindenska #5", HouseNumber(5), "explicit"),
        ("Илинденска15", HouseNumber(15), "glued"),
        ("ул.Илинденска15", HouseNumber(15), "glued"),
        ("ORCE NIKOLOV 72 SKOPJE", HouseNumber(72), "bare"),
    ],
)
def test_house_number_formats(text: str, hn: HouseNumber, role: str) -> None:
    p = parse_query(text)
    assert p.hn == hn
    assert p.hn_role == role
    assert not p.bb


def test_number_belonging_to_a_street_name_is_not_the_house_number() -> None:
    assert parse_query("Кеј 13 Ноември, Скопје").hn is None
    assert parse_query("ул. 11 Октомври 25").hn == HouseNumber(25)
    assert parse_query("ул. 50-та дивизија").hn is None
    assert parse_query("ул. 15-ти Корпус 3").hn == HouseNumber(3)
    assert parse_query("Улица 14 12").hn == HouseNumber(12)  # last bare number wins
    assert parse_query("ул. 1 бр. 5, Сарај").hn == HouseNumber(5)  # an explicit marker beats a bare number


def test_phone_postcode_unit_numbers_are_ignored() -> None:
    p = parse_query("Тел. 02/3123456, ул. Даме Груев 1, 1000 Скопје")
    assert p.hn == HouseNumber(1)
    assert p.postcode == "1000"
    assert "3123456" not in p.street_text and "1000" not in p.street_text
    q = parse_query("Orce Nikolov 72 lok. 3")
    assert q.hn == HouseNumber(72)
    assert parse_query("+389 2 3123456 Илинденска 4").hn == HouseNumber(4)


@pytest.mark.parametrize(
    "text",
    ["Партизанска бб", "Партизанска б.б.", "Партизанска б/б", "Partizanska bb", "Партизанска без број"],
)
def test_bb_flag(text: str) -> None:
    p = parse_query(text)
    assert p.bb and p.hn is None
    assert p.street_text.startswith(("Партизанска", "Partizanska"))
    assert "бб" not in p.street_text and "б.б" not in p.street_text


def test_bb_must_be_a_whole_token() -> None:
    assert not parse_query("Abbey Road 5").bb
    assert not parse_query("Бабовска 4").bb


@pytest.mark.parametrize(
    ("text", "prep", "landmark", "street"),
    [
        (
            "ул. Злате Михајловски бб, спроти ОУ Димитар Поп Георгиев - Беровски",
            "спроти",
            "ОУ Димитар Поп Георгиев - Беровски",
            "ул. Злате Михајловски",
        ),
        ("Партизанска бб кај Рамстор", "кај", "Рамстор", "Партизанска"),
        ("Partizanska bb kraj Ramstor, Skopje", "kraj", "Ramstor", "Partizanska , Skopje"),
        ("Партизанска бб до Рамстор Мол, Карпош", "до", "Рамстор Мол", "Партизанска , Карпош"),
        ("до Рамстор, ул. Партизанска бб", "до", "Рамстор", "ул. Партизанска"),
        ("Pranë Ramstor, Rr. Ilindeni", "Pranë", "Ramstor", "Rr. Ilindeni"),
        ("Rr. Ilindeni përballë Ramstor", "përballë", "Ramstor", "Rr. Ilindeni"),
        ("Ilindeni afër Vero", "afër", "Vero", "Ilindeni"),
        ("Ilindeni prapa Vero", "prapa", "Vero", "Ilindeni"),
        ("Илинденска бб покрај Веро", "покрај", "Веро", "Илинденска"),
        ("Илинденска бб крај Веро", "крај", "Веро", "Илинденска"),
        ("Илинденска наспроти Веро", "наспроти", "Веро", "Илинденска"),
        ("Илинденска бб близу Веро", "близу", "Веро", "Илинденска"),
        ("Илинденска бб зад Веро", "зад", "Веро", "Илинденска"),
    ],
)
def test_landmark_phrase(text: str, prep: str, landmark: str, street: str) -> None:
    p = parse_query(text)
    assert p.prep == prep
    assert p.landmark == landmark
    assert p.street_text == street


def test_preposition_inside_quotes_or_without_phrase_is_not_a_landmark() -> None:
    assert parse_query("Кафе „Кај Мајка“, Илинденска 5").landmark is None
    assert parse_query("Илинденска 5 до").landmark is None
    assert parse_query("Рамстор Мол").landmark is None


def test_number_inside_the_landmark_phrase_is_not_the_house_number() -> None:
    p = parse_query("ул. Мирче Ацев бб, кај ООУ 11 Октомври, Скопје")
    assert p.hn is None and p.landmark == "ООУ 11 Октомври"
    assert parse_query("Илинденска 5, до Рамстор 2").hn == HouseNumber(5)


def test_municipality_mentions_in_any_script() -> None:
    assert parse_query("Илинденска 5, Карпош").municipality == "Карпош"
    assert parse_query("Opština Karpoš").municipality == "Карпош"
    assert parse_query("Rr. Ilindeni 5, Qendër").municipality == "Центар"
    assert parse_query("Kisella Vodë").municipality == "Кисела Вода"
    assert parse_query("Gjorçe Petrov").municipality == "Ѓорче Петров"
    assert parse_query("Šuto Orizari").municipality == "Шуто Оризари"
    assert parse_query("ul. X 4, Gazi Baba opstina").municipality == "Гази Баба"
    assert parse_query("Илинденска 5, Скопје").municipality is None
    assert parse_query("Илинденска 5, Скопје").city_mentioned


def test_municipality_strong_flag() -> None:
    assert parse_query("Илинденска 5, Карпош").mentions[0].strong
    assert not parse_query("Клинички центар Мајка Тереза").mentions[0].strong


def test_settlement_mentions_need_a_place_table() -> None:
    recs = [
        {"kind": "address", "settlement": "Драчево", "names": {}},
        {"kind": "address", "settlement": "Скопје"},
    ]
    pt = PlaceTable.from_records(recs)
    assert parse_query("ул. Кита бр. 4, Драчево", pt).settlement == "Драчево"
    assert parse_query("ul. Kita 4 Dracevo", pt).settlement == "Драчево"
    assert parse_query("ул. Кита бр. 4, Драчево").settlement is None
    assert parse_query("ул. Кита 4, Скопје", pt).settlement is None  # the city is not a settlement


def test_street_name_and_ir_text() -> None:
    p = parse_query("ул. Орце Николов бр. 72, Карпош, Скопје")
    assert p.street_name == "ул. Орце Николов"
    assert p.street_core == "ул. Орце Николов , Карпош"
    assert parse_query("Илинденска15").ir_text == "Илинденска 15"
    assert parse_query("Илинденска 70-а").ir_text == "Илинденска 70а"
    assert parse_query("ул. 14 бр. 12").ir_text == "улица 14 бр. 12"
    assert "бб" not in parse_query("Партизанска бб кај Рамстор").ir_text


def test_number_candidates_order() -> None:
    p = parse_query("Улица 1 бр. 5")
    assert [c.value.num for c in p.number_candidates] == [5, 1]


@pytest.mark.parametrize(
    "text", [None, "", "   ", "!!!", "12", "бб", "до", ",,,", "\x00", "ул.", "№", "+", "9" * 40, "а" * 5000]
)
def test_never_raises_on_odd_input(text) -> None:
    p = parse_query(text)
    assert isinstance(p.ir_text, str) and isinstance(p.street_text, str)


def test_parser_is_deterministic() -> None:
    q = "ул. Злате Михајловски бб, спроти ОУ Димитар Поп Георгиев - Беровски, Карпош"
    assert parse_query(q) == parse_query(q)
