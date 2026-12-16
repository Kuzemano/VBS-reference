"""Tests for homoglyph folding (mixed Latin/Cyrillic tokens)."""

from __future__ import annotations

import pytest

from geoloc.normalize import fold_homoglyphs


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
