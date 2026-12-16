"""Tests for homoglyph folding (mixed Latin/Cyrillic tokens) and the retrieval analyzer."""

from __future__ import annotations

import pytest

from geoloc.normalize import MUNICIPALITY_ALIASES, analyze, ascii_fold, fold_homoglyphs
from geoloc.retrieval.baseline_text import to_ascii_latin


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Cкoпje", "Скопје"),
        ("Францe Прешерн", "Франце Прешерн"),
        ("Sид", "Ѕид"),
        ("sид", "ѕид"),
        ("Партизански одреди", "Партизански одреди"),  # all Cyrillic: unchanged
        ("Shkup", "Shkup"),
        ("Skopje", "Skopje"),
        ("Rr. Ilindenit", "Rr. Ilindenit"),
        ("Rr. Илинденит", "Rr. Илинденит"),  # 'Rr.' has no Cyrillic; the Cyrillic token is clean
    ],
)
def test_fold_cases(raw: str, expected: str) -> None:
    assert fold_homoglyphs(raw) == expected


def test_token_with_real_latin_letter_is_untouched() -> None:
    # 'h' is not a look-alike: the token is genuinely mixed and must not be rewritten.
    assert fold_homoglyphs("Скопhе") == "Скопhе"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Punctuation separates words: a Latin word glued to a Cyrillic one is never folded ...
        ("ул.Skopska 5", "ул.Skopska 5"),
        ("Скопје;Skopje", "Скопје;Skopje"),
        ("(Pece)Карпош", "(Pece)Карпош"),
        ("бул.Partizanski odredi", "бул.Partizanski odredi"),
        # ... and a mixed-script Cyrillic word glued to a Latin one is still folded.
        ("Cкопје-Shkup", "Скопје-Shkup"),
        ("ул.Францe Прешерн бр.5", "ул.Франце Прешерн бр.5"),
        ("Cкoпje2", "Скопје2"),
        ("Cкoпje_Skopje", "Скопје_Skopje"),
    ],
)
def test_letter_runs_are_folded_independently(raw: str, expected: str) -> None:
    assert fold_homoglyphs(raw) == expected


def test_hyphenated_token_all_homoglyphs_is_folded() -> None:
    # Every Latin letter of the token is a homoglyph, so the whole token is folded.
    assert fold_homoglyphs("Cкoпje-Cкoпje") == "Скопје-Скопје"


def test_whitespace_preserved() -> None:
    assert fold_homoglyphs("  Cкoпje \t Cкoпje\n") == "  Скопје \t Скопје\n"


def test_digits_and_punctuation_do_not_block_folding() -> None:
    assert fold_homoglyphs("Cкoпje,") == "Скопје,"
    assert fold_homoglyphs("15a") == "15a"  # no Cyrillic letter in the token: untouched


@pytest.mark.parametrize("value", [None, ""])
def test_none_and_empty(value: str | None) -> None:
    assert fold_homoglyphs(value) == value


def test_idempotent() -> None:
    once = fold_homoglyphs("Cкoпje Sид")
    assert fold_homoglyphs(once) == once


# --- transliteration (P2; reused by P4) ---------------------------------------------------------------------

from geoloc.normalize import strip_diacritics, to_latin_official, to_latin_plain  # noqa: E402


@pytest.mark.parametrize(
    ("cyr", "official", "plain"),
    [
        ("Ѓорче Петров", "Gjorche Petrov", "Gorce Petrov"),
        ("Шуто Оризари", "Shuto Orizari", "Suto Orizari"),
        ("Џамија", "Dzhamija", "Dzamija"),
        ("Љубљанска", "Ljubljanska", "Ljubljanska"),
        ("Ѕвезда", "Dzvezda", "Dzvezda"),
        ("Његошева", "Njegosheva", "Njegoseva"),
        ("Кисела Вода", "Kisela Voda", "Kisela Voda"),
        ("Ќемал Сејфула", "Kjemal Sejfula", "Kemal Sejfula"),
        ("Жданец", "Zhdanec", "Zdanec"),
        ("Чаир", "Chair", "Cair"),
        ("Скопје", "Skopje", "Skopje"),
        ("Партизански одреди", "Partizanski odredi", "Partizanski odredi"),
    ],
)
def test_transliteration_schemes(cyr: str, official: str, plain: str) -> None:
    assert to_latin_official(cyr) == official
    assert to_latin_plain(cyr) == plain


def test_transliteration_preserves_case_digits_and_punctuation() -> None:
    assert to_latin_official("ЖЕЛЕЗАРА") == "ZHELEZARA"
    assert to_latin_official("Железара") == "Zhelezara"
    assert to_latin_plain("ул. Илинденска 15/2, 1000 Скопје") == "ul. Ilindenska 15/2, 1000 Skopje"
    assert to_latin_official("бр. 15А") == "br. 15A"


def test_transliteration_leaves_latin_alone_and_handles_empty() -> None:
    assert to_latin_official("Shkup") == "Shkup"
    assert to_latin_official("") == ""
    assert to_latin_plain(None) is None
    # the plain scheme also strips Latin diacritics (Albanian/Croatian), the official one does not touch them
    assert to_latin_plain("Çair Gjorçe Petrov") == "Cair Gjorce Petrov"
    assert to_latin_official("Çair") == "Çair"


def test_strip_diacritics() -> None:
    assert strip_diacritics("Nëna Terezë, Çair") == "Nena Tereze, Cair"
    assert strip_diacritics("Скопје") == "Скопје"


# ---------------------------------------------------------------------------------------------------
# P4: ascii_fold / analyze
# ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "Cкoпje",
        "Шуто Оризари",
        "Ѓорче Петров",
        "Gjorçe Petrov",
        "ЖЕЛЕЗАРА",
        "Çair",
        "Qendër",
        "ул. Ќурчиска 5а",
        "",
    ],
)
def test_ascii_fold_matches_frozen_baseline_text(text: str) -> None:
    assert ascii_fold(text) == to_ascii_latin(text)


def test_ascii_fold_none_and_empty() -> None:
    assert ascii_fold(None) == "" and ascii_fold("") == ""


def test_analyze_homoglyphs_and_scripts_agree() -> None:
    # mixed-script "Cкoпje" -> Cyrillic -> latin; Cyrillic, official Latin and plain Latin all give one form
    assert analyze("Cкoпje") == ["skopje"]
    assert analyze("Скопје") == analyze("Skopje") == ["skopje"]
    assert analyze("Железара") == analyze("Zhelezara") == analyze("Zelezara")
    assert analyze("Ѓорче Петров") == analyze("Gjorche Petrov") == ["gorce", "petrov"]


@pytest.mark.parametrize("text", ["15 а", "15а", "15 A", "15А", "бр. 15 а"])
def test_analyze_glues_number_and_suffix(text: str) -> None:
    assert "15a" in analyze(text)


def test_analyze_does_not_glue_a_number_to_a_following_word() -> None:
    assert analyze("8 Септември") == ["8", "septemvri"]
    assert analyze("20-ти Октомври") == ["20", "ti", "oktomvri"]
    assert analyze("239 Б") == ["239b"]


def test_analyze_numbered_street_emits_joined_token() -> None:
    assert analyze("Улица 14") == ["ulica_14", "14"]
    assert analyze("ulica 14 12") == ["ulica_14", "14", "12"]
    assert analyze("Улица Охридска") == ["ohridska"]  # no number, no join token
    assert analyze("ул. 14") == ["14"]  # only the word "улица" forms a numbered street name


def test_analyze_drops_bb_and_structural_tokens() -> None:
    assert analyze("ул. Партизански одреди бб") == ["partizanski", "odredi"]
    assert analyze("Партизански одреди BB") == ["partizanski", "odredi"]
    assert analyze("Rr. Ilindenit nr. 5") == ["ilindenit", "5"]
    assert analyze("Општина Карпош") == ["karpos"]
    assert analyze("Opshtina Karposh") == ["karpos"]
    assert analyze("Komuna Saraj") == ["saraj"]
    assert analyze("Адреса: Илинденска 3") == analyze("Седиште: Илинденска 3") == ["ilindenska", "3"]


@pytest.mark.parametrize(
    "text",
    [
        "до Рамстор", "кај Рамстор", "спроти Рамстор", "зад Рамстор", "pranë Ramstor",
        "afër Ramstor", "përballë Ramstor", "prapa Ramstor", "te Ramstor", "kaj Ramstor",
    ],
)  # fmt: skip
def test_analyze_drops_prepositions(text: str) -> None:
    assert analyze(text) == ["ramstor"]


@pytest.mark.parametrize(
    "text",
    [
        "бул. Партизански одреди", "Bul. Partizanski Odredi", "blvd Partizanski odredi",
        "Bulevardi Partizanski odredi", "Булевар Партизански одреди",
    ],
)  # fmt: skip
def test_analyze_canonicalises_boulevard(text: str) -> None:
    assert analyze(text)[0] == "bulevar" and analyze(text)[1:] == ["partizanski", "odredi"]


def test_analyze_canonicalises_city_square_and_quay() -> None:
    assert analyze("Shkup") == analyze("Skup") == analyze("Скопје") == ["skopje"]
    assert analyze("Sheshi Nënë Tereza") == ["plostad", "nene", "tereza"]
    assert analyze("Плоштад Македонија") == ["plostad", "makedonija"]
    assert analyze("Кеј 13 Ноември") == ["kej", "13", "noemvri"]


def test_analyze_punctuation_quotes_and_case() -> None:
    assert (
        analyze("„ул.Скопска 5“")
        == analyze("«УЛ. СКОПСКА 5»")
        == analyze("'ул. скопска 5'")
        == ["skopska", "5"]
    )


def test_analyze_albanian_municipality_aliases() -> None:
    # Qendër (Centre) is an alias of the Центар municipality: the table holds it and it analyzes to qender
    assert "Qendër" in MUNICIPALITY_ALIASES["Центар"]
    assert analyze("Qendër") == ["qender"]
    assert analyze("Çair") == analyze("Чаир") == ["cair"]
    assert analyze("Kisella Vodë") == ["kisella", "vode"]
    assert set(MUNICIPALITY_ALIASES) == {
        "Центар", "Чаир", "Карпош", "Кисела Вода", "Ѓорче Петров", "Шуто Оризари",
        "Гази Баба", "Бутел", "Сарај", "Аеродром",
    }  # fmt: skip


@pytest.mark.parametrize("text", [None, "", "   ", "...", 5, ["ул."]])
def test_analyze_never_raises(text) -> None:
    assert analyze(text) == []


def test_analyze_returns_a_fresh_list() -> None:
    a = analyze("Илинденска 3")
    a.append("x")
    assert analyze("Илинденска 3") == ["ilindenska", "3"]


def test_analyze_is_idempotent_on_its_output_tokens() -> None:
    toks = analyze("ул. Партизански одреди бр. 15 а, Скопје")
    assert analyze(" ".join(toks)) == toks
