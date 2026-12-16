"""Reference solution (Predlog.md 4.1): normalize the text, BM25 search, answer = the best match.

Run:  python geocode.py --input /input --output /output
Data: © OpenStreetMap contributors, ODbL 1.0.
"""

import argparse
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

# Cyrillic -> Latin (official Macedonian romanization, no diacritics)
CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ѓ": "gj", "е": "e", "ж": "zh", "з": "z",
    "ѕ": "dz", "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "ќ": "kj", "у": "u", "ф": "f", "х": "h",
    "ц": "c", "ч": "ch", "џ": "dzh", "ш": "sh",
}  # fmt: skip
STOP_WORDS = {"ul", "bul", "br", "ulica"}  # ул., бул., бр., улица
SKOPJE_CENTRE = (41.9965, 21.4314)  # answer when nothing matches


def normalize(text):
    """'ул. Партизански одреди бр. 15, Скопје' -> ['partizanski', 'odredi', '15', 'skopje']"""
    text = "".join(CYRILLIC.get(ch, ch) for ch in text.lower())
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    return [w for w in re.findall(r"[a-z0-9]+", text) if w not in STOP_WORDS]


def record_text(rec):
    """The searchable text of a gazetteer record: all its names, street, number, settlement, municipality."""
    parts = list((rec.get("names") or {}).values())
    parts += [rec.get("street"), rec.get("housenumber"), rec.get("settlement"), rec.get("municipality")]
    return " ".join(str(p) for p in parts if p)


class BM25:
    def __init__(self, docs, k1=1.2, b=0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in docs]
        self.lengths = [len(d) for d in docs]
        self.avg_length = sum(self.lengths) / len(docs)
        self.index = defaultdict(list)  # word -> the documents that contain it
        for i, doc in enumerate(self.docs):
            for word in doc:
                self.index[word].append(i)
        n = len(docs)
        self.idf = {w: math.log(1 + (n - len(ids) + 0.5) / (len(ids) + 0.5)) for w, ids in self.index.items()}

    def best(self, words):
        """Index of the best-scoring document, or None if no word matches."""
        scores = Counter()
        for word in set(words):
            for i in self.index.get(word, []):
                tf = self.docs[i][word]
                norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_length)
                scores[i] += self.idf[word] * tf * (self.k1 + 1) / (tf + norm)
        if not scores:
            return None
        return max(scores, key=lambda i: (scores[i], -i))  # on a tie, the first record wins


def read_jsonl(path):
    with open(path, encoding="utf-8-sig") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/output")
    args = parser.parse_args()

    gazetteer = read_jsonl(Path(args.input) / "gazetteer" / "gazetteer.jsonl")
    queries = read_jsonl(Path(args.input) / "queries.jsonl")
    bm25 = BM25([normalize(record_text(rec)) for rec in gazetteer])

    Path(args.output).mkdir(parents=True, exist_ok=True)
    with open(Path(args.output) / "predictions.jsonl", "w", encoding="utf-8", newline="\n") as out:
        for q in queries:
            i = bm25.best(normalize(q.get("text") or ""))
            if i is None:
                row = {"id": q["id"], "lat": SKOPJE_CENTRE[0], "lon": SKOPJE_CENTRE[1]}
            else:
                rec = gazetteer[i]
                row = {"id": q["id"], "lat": rec["lat"], "lon": rec["lon"], "osm_id": rec["osm_id"]}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(queries)} predictions written")


if __name__ == "__main__":
    main()
