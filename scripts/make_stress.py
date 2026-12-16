"""Generator-bias guard: deterministic perturbations of the dev query texts (independent of the generator).

    python -m scripts.make_stress [--queries data/queries/dev.jsonl --key data/queries/dev_key.jsonl]
        [--out-dir data/queries] [--seed 20261216]

Every dev query gets one primary perturbation and, for 30% of the queries, a second one. The answer does not
change, so the key is the dev key with the ids renamed (``st_<dev id>``); ``ktype`` stays the original one and
``perturb`` records what was done. This script deliberately imports nothing from ``geoloc`` so that it shares
no code (and no blind spots) with the training-query generator. Perturbations:

reorder     comma parts in reverse order, or the last word moved to the front (place before street)
drop_city   Скопје / Skopje / Shkup removed
glue_ul     "ул. Скопска" -> "ул.Скопска" (also ul., бул., bul.)
caps        ALL CAPS
quotes      the first part wrapped in „…“, «…», '…' or "…"
prefix      "Адреса: " or "Седиште: " in front
abbr        mixed abbreviations / long forms (улица/ул./ul., бр./број/br./nr., бул./булевар)
wrong_muni  an unrelated ", Општина X" appended (X is not the target's municipality)
drop_muni   a trailing municipality / "Општина X" removed
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path

DEFAULT_SEED = 20261216
MUNICIPALITIES = (
    "Центар",
    "Чаир",
    "Карпош",
    "Кисела Вода",
    "Ѓорче Петров",
    "Шуто Оризари",
    "Гази Баба",
    "Бутел",
    "Сарај",
    "Аеродром",
)
_CITY = re.compile(r"\s*,?\s*\b(Скопје|Скопjе|Skopje|Shkup|скопје|skopje)\b\s*,?", re.IGNORECASE)
_MUNI_TAIL = re.compile(
    r"\s*,?\s*(Општина\s+)?(" + "|".join(re.escape(m) for m in MUNICIPALITIES) + r")\s*$", re.IGNORECASE
)
_GLUE = re.compile(r"\b(ул|ul|бул|bul)\.\s+", re.IGNORECASE)
_ABBR_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\bулица\b", ("ул.", "ул")),
    (r"\bул\.", ("улица", "ul.")),
    (r"\bul\.", ("ulica", "ул.")),
    (r"\bбр\.", ("број", "br.", "nr.")),
    (r"\bbr\.", ("broj", "бр.")),
    (r"\bбул\.", ("булевар", "bul.")),
    (r"\bбулевар\b", ("бул.", "bul.")),
)


def _h(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).digest()[:8], "big")


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" ,")


def reorder(text: str, h: int, key: dict) -> str | None:
    if "," in text:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        return ", ".join(reversed(parts)) if len(parts) > 1 else None
    words = text.split()
    return " ".join([words[-1], *words[:-1]]) if len(words) >= 3 else None


def drop_city(text: str, h: int, key: dict) -> str | None:
    out = _tidy(_CITY.sub(" ", text, count=1))
    return out if out and out != text else None


def glue_ul(text: str, h: int, key: dict) -> str | None:
    out = _GLUE.sub(lambda m: m.group(1) + ".", text, count=1)
    return out if out != text else None


def caps(text: str, h: int, key: dict) -> str | None:
    out = text.upper()
    return out if out != text else None


def quotes(text: str, h: int, key: dict) -> str | None:
    left, right = (("„", "“"), ("«", "»"), ("'", "'"), ('"', '"'))[h % 4]
    parts = text.split(",", 1)
    head = parts[0].strip()
    if not head:
        return None
    rest = ("," + parts[1]) if len(parts) > 1 else ""
    return f"{left}{head}{right}{rest}"


def prefix(text: str, h: int, key: dict) -> str | None:
    return ("Адреса: " if h % 2 else "Седиште: ") + text


def abbr(text: str, h: int, key: dict) -> str | None:
    out = text
    changed = False
    for i, (pat, repl) in enumerate(_ABBR_RULES):
        if re.search(pat, out, flags=re.IGNORECASE) and _h(h, i) % 3 != 0:
            out = re.sub(pat, repl[_h(h, i, "r") % len(repl)], out, count=1, flags=re.IGNORECASE)
            changed = True
    return out if changed else None


def wrong_muni(text: str, h: int, key: dict) -> str | None:
    true = key.get("municipality")
    others = [m for m in MUNICIPALITIES if m != true]
    return f"{text}, Општина {others[h % len(others)]}"


def drop_muni(text: str, h: int, key: dict) -> str | None:
    out = _tidy(_MUNI_TAIL.sub("", text))
    return out if out and out != text else None


OPS: tuple[tuple[str, Callable[[str, int, dict], str | None]], ...] = (
    ("reorder", reorder),
    ("drop_city", drop_city),
    ("glue_ul", glue_ul),
    ("caps", caps),
    ("quotes", quotes),
    ("prefix", prefix),
    ("abbr", abbr),
    ("wrong_muni", wrong_muni),
    ("drop_muni", drop_muni),
)


def perturb(text: str, qid: str, key: dict, seed: int = DEFAULT_SEED) -> tuple[str, list[str]]:
    """Apply one primary and (30% of the time) one secondary perturbation; return (new text, op names)."""
    done: list[str] = []
    cur = text
    start = _h(seed, qid, "primary") % len(OPS)
    wanted = 2 if _h(seed, qid, "second") % 10 < 3 else 1
    used: set[int] = set()
    for step in range(wanted):
        first = start if step == 0 else _h(seed, qid, "op2") % len(OPS)
        for off in range(len(OPS)):
            i = (first + off) % len(OPS)
            if i in used:
                continue
            name, fn = OPS[i]
            new = fn(cur, _h(seed, qid, name), key)
            if new is not None and new.strip():
                cur = new
                done.append(name)
                used.add(i)
                break
    return cur, done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", default="data/queries/dev.jsonl")
    ap.add_argument("--key", default="data/queries/dev_key.jsonl")
    ap.add_argument("--out-dir", default="data/queries")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = ap.parse_args(argv)

    def read(path: str) -> list[dict]:
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    queries = read(args.queries)
    keys = {r["id"]: r for r in read(args.key)}
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with (
        open(out_dir / "stress.jsonl", "w", encoding="utf-8", newline="\n") as fq,
        open(out_dir / "stress_key.jsonl", "w", encoding="utf-8", newline="\n") as fk,
    ):
        for q in queries:
            key = keys[q["id"]]
            text, ops = perturb(q["text"], q["id"], key, args.seed)
            new_id = "st_" + q["id"]
            fq.write(json.dumps({"id": new_id, "text": text}, ensure_ascii=False) + "\n")
            fk.write(
                json.dumps(
                    {**key, "id": new_id, "perturb": ops, "orig_id": q["id"], "orig_text": q["text"]},
                    ensure_ascii=False,
                )
                + "\n"
            )
            for o in ops:
                counts[o] = counts.get(o, 0) + 1
    summary = dict(sorted(counts.items()))
    print(f"wrote {len(queries)} stress queries to {out_dir}; perturbation counts: {summary}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
