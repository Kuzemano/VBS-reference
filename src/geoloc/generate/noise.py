"""Typing noise for K2 queries: character edits on street words, abbreviations and truncations.

Every function takes an explicit ``random.Random`` so output is reproducible. Digits are never edited: typo
functions only touch words that consist of letters only (house numbers are separate fields in the draft).
"""

from __future__ import annotations

import random

CYR_ALPHABET = "абвгдѓежзѕијклљмнњопрстќуфхцчџш"
LAT_ALPHABET = "abcdefghijklmnopqrstuvwxyz"

# Macedonian keyboard rows (physical layout); neighbours are the keys left/right and the ones above/below.
_KB_ROWS = ("љњертзуиопшѓ", "асдфгхјклчќж", "ѕџцвбнм")
_KB_LAT_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")


def keyboard_neighbors(ch: str) -> list[str]:
    """Letters on keys adjacent to ``ch`` (lower-case); empty if ``ch`` is not on the layout."""
    low = ch.lower()
    for rows in (_KB_ROWS, _KB_LAT_ROWS):
        for r, row in enumerate(rows):
            c = row.find(low)
            if c < 0:
                continue
            out: list[str] = []
            for dr in (-1, 0, 1):
                rr = r + dr
                if not 0 <= rr < len(rows):
                    continue
                for dc in (-1, 0, 1):
                    cc = c + dc
                    if (dr, dc) == (0, 0) or not 0 <= cc < len(rows[rr]):
                        continue
                    out.append(rows[rr][cc])
            return sorted(set(out))
    return []


def _alphabet_for(word: str) -> str:
    return CYR_ALPHABET if any(ord(c) > 0x400 for c in word) else LAT_ALPHABET


def is_editable_word(word: str) -> bool:
    """Only plain alphabetic words of 3+ letters are edited (never numbers, abbreviations, hyphenated)."""
    return len(word) >= 3 and word.isalpha()


def _match_case(new: str, like: str) -> str:
    return new.upper() if like.isupper() else new.lower()


def typo_word(word: str, rng: random.Random, op: str | None = None) -> tuple[str, str] | None:
    """Apply ONE character edit to ``word``; return ``(new_word, description)`` or ``None`` if impossible.

    Operations: ``sub`` (random letter), ``kb`` (keyboard-adjacent letter), ``del``, ``ins``, ``swap``
    (transposition of two adjacent different letters). The first letter is changed only 15% of the time.
    """
    if not is_editable_word(word):
        return None
    ops = ["sub", "kb", "del", "ins", "swap"]
    alphabet = _alphabet_for(word)
    n = len(word)
    for _ in range(8):
        chosen = op or rng.choice(ops)
        lo = 0 if rng.random() < 0.15 else 1
        if chosen == "swap":
            i = rng.randrange(lo, n - 1)
            if word[i].lower() == word[i + 1].lower():
                continue
            new = word[:i] + word[i + 1] + word[i] + word[i + 2 :]
            return new, f"typo:swap:{word[i]}{word[i + 1]}"
        i = rng.randrange(lo, n)
        old = word[i]
        if chosen == "del":
            if n <= 3:
                continue
            return word[:i] + word[i + 1 :], f"typo:del:{old}"
        if chosen == "ins":
            ch = _match_case(rng.choice(alphabet), word[max(i - 1, 0)])
            return word[:i] + ch + word[i:], f"typo:ins:{ch}"
        if chosen == "kb":
            near = [c for c in keyboard_neighbors(old) if c in alphabet]
            if not near:
                chosen = "sub"
            else:
                ch = _match_case(rng.choice(near), old)
                return word[:i] + ch + word[i + 1 :], f"typo:kb:{old}>{ch}"
        if chosen == "sub":
            ch = _match_case(rng.choice(alphabet.replace(old.lower(), "")), old)
            return word[:i] + ch + word[i + 1 :], f"typo:sub:{old}>{ch}"
    return None


def apply_typos(words: list[str], rng: random.Random, n_edits: int) -> tuple[list[str], list[str]]:
    """Apply up to ``n_edits`` character edits to the words (at most one per word). Digits are never touched.

    Returns the new word list and the list of edit descriptions actually applied.
    """
    out = list(words)
    edits: list[str] = []
    candidates = [i for i, w in enumerate(out) if is_editable_word(w)]
    rng.shuffle(candidates)
    for i in candidates[:n_edits]:
        res = typo_word(out[i], rng)
        if res is not None:
            out[i], desc = res
            edits.append(desc)
    return out, edits


# Whole-word abbreviations of street-name words (lower-case key -> abbreviation).
WORD_ABBREVIATIONS: dict[str, str] = {
    "булевар": "бул.",
    "улица": "ул.",
    "свети": "Св.",
    "света": "Св.",
    "светог": "Св.",
    "митрополит": "Митр.",
    "доктор": "Д-р",
    "професор": "Проф.",
    "генерал": "Ген.",
    "одреди": "одр.",
    "бригада": "бриг.",
    "македонска": "Мак.",
    "македонски": "Мак.",
}


def abbreviate_word(word: str) -> str | None:
    """Table abbreviation of one street word, or ``None`` if the table has none."""
    return WORD_ABBREVIATIONS.get(word.lower())


def truncate_word(word: str, rng: random.Random) -> str | None:
    """Cut a long alphabetic word and add a dot ("Стокхолмска" -> "Стокх."). Keeps at least 5 letters, so the
    word needs at least 7."""
    if len(word) < 7 or not word.isalpha():
        return None
    keep = rng.randint(5, min(7, len(word) - 2))
    return word[:keep] + "."
