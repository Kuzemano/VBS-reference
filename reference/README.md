# Reference solution (simple)

The reference solution of our challenge, as described in `Predlog.md` section 4.1. Two short files:

| File | What it does |
|---|---|
| `geocode.py` (~240 lines) | Reads the queries and the gazetteer, finds each query's best match with BM25, writes the predictions. |
| `score.py` (~70 lines) | The official metric: distance in metres, 1 point up to 50 m, falling to 0 at 1 km, averaged. |

## How `geocode.py` works

1. **Normalize** (`to_latin`, `tokenize`): every spelling becomes the same lower-case Latin words.
   `"ул. Партизански одреди бр. 15а, Скопје"` and `"Partizanski odredi 15a Skopje"` both become
   `partizanski odredi 15a skopje`. Words `ул`, `бул`, `бр`, `улица` and punctuation are dropped.
2. **Index** (`BM25`): every gazetteer record becomes one small "document" (its names, street, number,
   settlement, municipality). BM25 gives each document a score for a query: matching words count, rare
   words count more, long documents count a little less.
3. **Answer**: the coordinates of the best document. If nothing matches, the centre of Skopje.

It is simple on purpose: it does not know old street names, landmarks ("до Рамстор") or how house
numbers work, so other teams have room to do better.

## Run

```
python reference/geocode.py --input <dir with queries.jsonl and gazetteer/gazetteer.jsonl> --output <dir>
python reference/score.py <dir>/predictions.jsonl <key.jsonl>
```

Docker (from the project root): see the comments at the top of `reference/Dockerfile`.

## Scores

| Set | Score |
|---|---|
| dev (1,500 generated queries) | 0.9354 |
| real addresses (50, from institutions' web pages) | 0.7595 |

`geocode.py` gives byte-identical answers to the project's earlier reference (`python -m geoloc.predict
--mode baseline`) on the dev, train, stress, handmade, missing-number and real sets
(`tests/test_reference.py` checks the normalization and a sample).

Data: © OpenStreetMap contributors, ODbL 1.0.
