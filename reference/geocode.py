"""Reference solution of "Најди ја адресата" (Predlog.md section 4.1): BM25 search, top-1 answer.

    python geocode.py [--input /input] [--output /output]

Reads   <input>/queries.jsonl                 {"id": "q1", "text": "ул. Партизански одреди 15, Карпош"}
        <input>/gazetteer/gazetteer.jsonl     one place per line, with lat/lon
Writes  <output>/predictions.jsonl            {"id": "q1", "lat": 42.004, "lon": 21.408, "osm_id": "way/1"}

Three steps, deliberately simple (it knows nothing about old names, landmarks or house-number logic):
  1. normalize: lower case, everything in diacritic-free Latin, drop punctuation and "ул./бул./бр./улица";
  2. index:     BM25 over each gazetteer record's text (names, street, number, settlement, municipality);
  3. answer:    the coordinates of the best-scoring record. No match (or no text): the Skopje centre.

Every query id gets exactly one output line. Data: © OpenStreetMap contributors, ODbL 1.0.
"""

import argparse
import json
import math
import re
import statistics
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np

# ------------------------------------------------------------------------------------------------
# 1. Normalization
# ------------------------------------------------------------------------------------------------
# Latin letters that look exactly like Cyrillic ones. Inside an otherwise Cyrillic word they are turned
# into Cyrillic first, so a mistyped "Cкoпje" (Latin C, o, j) still becomes "skopje".
HOMOGLYPHS = str.maketrans("AaBCcEeHJjKkMOoPpTXxYySs", "АаВСсЕеНЈјКкМОоРрТХхУуЅѕ")
LETTER_RUN = re.compile(r"[^\W\d_]+")

# Cyrillic -> Latin without diacritics (ш -> s, ч -> c, ж -> z, ќ -> k, ѓ -> g, џ/ѕ -> dz).
CYRILLIC_TO_LATIN = str.maketrans(
    {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ѓ": "g", "е": "e", "ж": "z", "з": "z",
        "ѕ": "dz", "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj",
        "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "ќ": "k", "у": "u", "ф": "f", "х": "h",
        "ц": "c", "ч": "c", "џ": "dz", "ш": "s",
        "ѝ": "i", "й": "j", "ё": "e", "э": "e", "ы": "i", "ю": "ju", "я": "ja", "щ": "sc", "ъ": "",
        "ь": "", "ђ": "dj", "ћ": "c",
    }
)  # fmt: skip
# Official Latin spellings collapse to the same form ("Shuto" and "Шуто" both become "suto").
DIGRAPHS = re.compile(r"dzh|zh|sh|ch|kj|gj")
DIGRAPH_TO = {"dzh": "dz", "zh": "z", "sh": "s", "ch": "c", "kj": "k", "gj": "g"}
# Latin letters that Unicode decomposition does not reduce to a plain letter.
LATIN_EXTRA = {"đ": "d", "ß": "ss", "ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "ı": "i"}
STOP_WORDS = {"ul", "bul", "br", "ulica"}  # ул., бул., бр., улица
NON_ALNUM = re.compile(r"[^a-z0-9]+")


def is_cyrillic(ch):
    return "Ѐ" <= ch <= "ӿ" and ch.isalpha()


def fix_homoglyphs(word_match):
    word = word_match.group(0)
    if not any(is_cyrillic(ch) for ch in word):
        return word
    for ch in word:
        latin = ch.isalpha() and unicodedata.name(ch, "").startswith("LATIN")
        if latin and ch not in "AaBCcEeHJjKkMOoPpTXxYySs":
            return word  # a real Latin letter: leave the word alone
    return word.translate(HOMOGLYPHS)


def strip_accents(text):
    """Remove accents from non-Cyrillic letters ("Çair" -> "Cair"); Cyrillic stays as it is."""
    out = []
    for ch in text:
        if ch.isascii() or "Ѐ" <= ch <= "ӿ":
            out.append(ch)
        else:
            ch = LATIN_EXTRA.get(ch, ch)
            out.append("".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c)))
    return "".join(out)


def to_latin(text):
    """Any spelling (Cyrillic, Latin, Albanian, mixed) -> lower-case Latin without diacritics."""
    if not text:
        return ""
    text = unicodedata.normalize("NFC", text)
    text = LETTER_RUN.sub(fix_homoglyphs, text)
    text = strip_accents(text.lower())
    text = DIGRAPHS.sub(lambda m: DIGRAPH_TO[m.group(0)], text)
    return text.translate(CYRILLIC_TO_LATIN)


def tokenize(text):
    """Example: "ул. Партизански одреди бр. 15а" -> ["partizanski", "odredi", "15a"]."""
    return [t for t in NON_ALNUM.sub(" ", to_latin(text)).split() if t not in STOP_WORDS]


# ------------------------------------------------------------------------------------------------
# 2. BM25 index
# ------------------------------------------------------------------------------------------------
def record_text(rec):
    """All names of a gazetteer record, plus street, house number, settlement and municipality."""
    names = rec.get("names") if isinstance(rec.get("names"), dict) else {}
    parts = [v for _, v in sorted(names.items()) if isinstance(v, str)]
    for key in ("street", "housenumber", "settlement", "municipality"):
        v = rec.get(key)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, int) and not isinstance(v, bool):
            parts.append(str(v))
    return " ".join(p for p in parts if p)


class BM25:
    """Okapi BM25. For a query q and a document d, summed over the query words t:

    idf(t) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(d) / avg_len))
    """

    def __init__(self, docs, k1=1.2, b=0.75):
        n_docs = len(docs)
        doc_len = np.array([len(d) for d in docs], dtype=np.float64)
        avg_len = float(doc_len.mean()) if n_docs and doc_len.sum() > 0 else 1.0
        length_norm = k1 * (1.0 - b + b * doc_len / avg_len)

        postings = {}  # word -> ([doc ids], [term frequencies])
        for doc_id, words in enumerate(docs):
            for word, tf in Counter(words).items():
                ids, tfs = postings.setdefault(word, ([], []))
                ids.append(doc_id)
                tfs.append(float(tf))

        self.n_docs = n_docs
        self.weights = {}  # word -> (doc ids, BM25 weight of the word in each of those docs)
        for word, (ids, tfs) in postings.items():
            ids, tf = np.array(ids, dtype=np.int64), np.array(tfs, dtype=np.float64)
            df = float(len(ids))
            idf = math.log1p((n_docs - df + 0.5) / (df + 0.5))
            self.weights[word] = (ids, tf * (k1 + 1.0) / (tf + length_norm[ids]) * idf)

    def best(self, words):
        """Index of the best-scoring document (the first one on a tie), or None if no word matches."""
        counts = Counter(w for w in words if w in self.weights)
        if not counts or self.n_docs == 0:
            return None
        scores = np.zeros(self.n_docs, dtype=np.float64)
        for word in sorted(counts):
            ids, weight = self.weights[word]
            scores[ids] += weight * counts[word]
        i = int(np.argmax(scores))
        return i if scores[i] > 0.0 else None


# ------------------------------------------------------------------------------------------------
# 3. Input and output
# ------------------------------------------------------------------------------------------------
def read_jsonl(path):
    """Yield the JSON objects of a file, skipping broken lines (with a warning)."""
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        for n, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                print(f"warning: {path}:{n}: not valid JSON, skipped", file=sys.stderr)
                continue
            if isinstance(obj, dict):
                yield obj


def valid_coord(lat, lon):
    return math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180


def load_gazetteer(path):
    """Gazetteer records with float lat/lon; records without usable coordinates are skipped."""
    records = []
    for rec in read_jsonl(path):
        try:
            lat, lon = float(rec["lat"]), float(rec["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if valid_coord(lat, lon):
            rec["lat"], rec["lon"] = lat, lon
            records.append(rec)
    return records


def skopje_centre(records):
    """Median position of all addresses and POIs: the answer when nothing matches."""
    points = [(r["lat"], r["lon"]) for r in records if r.get("kind") in ("address", "poi")]
    if not points:
        return 42.0, 21.43
    return float(statistics.median(p[0] for p in points)), float(statistics.median(p[1] for p in points))


def main():
    ap = argparse.ArgumentParser(description="Reference geocoder: BM25 top-1.")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/output")
    args = ap.parse_args()
    in_dir, out_dir = Path(args.input), Path(args.output)

    records = load_gazetteer(in_dir / "gazetteer" / "gazetteer.jsonl")
    index = BM25([tokenize(record_text(r)) for r in records])
    centre = skopje_centre(records)
    print(f"indexed {len(records)} gazetteer records", file=sys.stderr)

    rows, seen = [], set()
    for q in read_jsonl(in_dir / "queries.jsonl"):
        qid = q.get("id")
        key = json.dumps(qid, ensure_ascii=False)
        if not isinstance(qid, (str, int)) or isinstance(qid, bool) or key in seen:
            continue  # no usable id, or an id seen before (the first one wins)
        seen.add(key)
        text = q.get("text") if isinstance(q.get("text"), str) else ""
        best = index.best(tokenize(text)) if text.strip() else None
        if best is None:
            rows.append({"id": qid, "lat": centre[0], "lon": centre[1]})
            continue
        rec = records[best]
        row = {"id": qid, "lat": rec["lat"], "lon": rec["lon"]}
        if isinstance(rec.get("osm_id"), str) and rec["osm_id"]:
            row["osm_id"] = rec["osm_id"]
        rows.append(row)

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / "predictions.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(out_dir / "predictions.jsonl")  # the finished file replaces any old one in one step
    print(f"wrote {len(rows)} predictions", file=sys.stderr)


if __name__ == "__main__":
    main()
