# Reference solution

The simple reference solution of our challenge (Predlog.md section 4.1), in plain Python.

| File | Lines | What it does |
|---|---|---|
| `geocode.py` | ~95 | reads the queries and the gazetteer, finds each query's best match with BM25, writes the answers |
| `score.py` | ~45 | the official metric: 1 point up to 50 m, falling to 0 at 1 km, averaged over all queries |
| `Dockerfile` | 6 | the competition image |

## The three steps (`geocode.py`)

1. **Normalize** (`normalize`): lower case, Cyrillic to Latin (ж → zh, ш → sh, ...), accents removed,
   punctuation and the words ул., бул., бр., улица dropped.
   `"ул. Партизански одреди бр. 15, Скопје"` → `partizanski odredi 15 skopje`.
2. **Index** (`BM25`): every gazetteer record is a small document (its names, street, number, settlement,
   municipality). BM25 scores documents by the query words they contain; rare words count more.
3. **Answer**: the coordinates of the best document; if no word matches, the centre of Skopje.

It is simple on purpose: it knows nothing about old street names, landmarks ("до Рамстор"), Albanian or
house-number logic, so other teams have room to do better.

## Run

```
python reference/geocode.py --input <dir with queries.jsonl and gazetteer/gazetteer.jsonl> --output <dir>
python reference/score.py <dir>/predictions.jsonl <key.jsonl>
docker build -f reference/Dockerfile -t r1-reference .
docker run --rm --network none -v <in>:/input:ro -v <out>:/output r1-reference
```

## Scores

| Set | Queries | Score |
|---|---|---|
| dev (generated) | 1,500 | 0.9244 |
| stress (heavier typos) | 1,500 | 0.9093 |
| real addresses (institutions' web pages) | 50 | 0.7593 |

About 15 s for 1,500 queries on a laptop. Data: © OpenStreetMap contributors, ODbL 1.0.
