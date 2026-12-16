# Code walkthrough: what each part does, in plain words

This is a guide for someone who has never opened the code. Read it top to bottom once (about 30 minutes),
then use the file map in section 5 as a reference.

---

## 1. The problem in 30 seconds

People write addresses messily: `ул. Партизански одреди бр. 15, Карпош`, `Partizanski odredi 15 Skopje`,
`кафе до Камен мост`, `Rr. Partizanski odredi nr. 15, Shkup`. The competition gives us about 2,000 such
texts, and for each one we must answer with a point on the map (latitude, longitude) inside Skopje.

- Within **50 m** of the true spot: full point (1.0).
- From 50 m to **1 km**: partial credit, falling linearly to 0.
- Further than 1 km: 0.

Final score = the average over all queries. Our dev score is **0.9926** (Hybrid) and **0.9786** (Pure IR).

---

## 2. The idea in one picture

```
                 BUILD TIME (once)                                  RUN TIME (in Docker, per competition run)
 ┌──────────────────────────────┐                     ┌───────────────────────────────────────────────────────┐
 │ OSM map file (.pbf)          │                     │ /input/queries.jsonl   /input/gazetteer/gazetteer.jsonl│
 │   │ gazetteer/extract.py     │                     │        │                        │                      │
 │   ▼                          │                     │        │                 build search indexes          │
 │ gazetteer.jsonl  ────────────┼── same format as ──▶│        │                 (+ knowledge graph in Hybrid)  │
 │ (14,068 places: addresses,   │   the organisers'   │        ▼                        ▼                      │
 │  shops, schools, streets…)   │   file              │  1. clean the text   2. search: which records match? │
 │   │ generate/*.py            │                     │  3. (Hybrid) reason: right street, right number,     │
 │   ▼                          │                     │     near the landmark?                               │
 │ practice queries + answers   │                     │  4. write one (lat, lon) per query                   │
 │ (to measure and tune)        │                     │        ▼                                              │
 └──────────────────────────────┘                     │ /output/predictions.jsonl                            │
                                                      └───────────────────────────────────────────────────────┘
```

The core trick: **we never compute coordinates from text directly.** We keep a list of known places with
their coordinates (the *gazetteer*), find which entry the query is talking about, and return that entry's
coordinates. It is like a search engine whose "documents" are places.

---

## 3. The two halves of the project

| Half | What it is | Is it in the submission? |
|---|---|---|
| **Data preparation** (`src/geoloc/gazetteer/`, `src/geoloc/generate/`, most of `scripts/`) | Turns the OSM map into the gazetteer, and generates fake-but-realistic practice queries with known answers so we can measure ourselves | No (only the gazetteer builder runs once inside Docker, to bake in a backup copy) |
| **The predictor** (`predict.py`, `io.py`, `normalize.py`, `retrieval/`, `parse.py`, `kg.py`, `hybrid.py`, `geo.py`) | Reads queries, finds the place, writes answers | **Yes**: this is what the organisers run |

If you only have time for one half, learn the predictor.

---

## 4. Follow one query through the code

Query: **`ул. Партизански одреди бр. 15, Карпош`** (real output from the code, not made up).

### Step 1: Read the input (`predict.py`, `io.py`)
`predict.run()` reads `/input/queries.jsonl` line by line. Broken lines are skipped with a warning,
duplicate ids are dropped, and every id that could be read is guaranteed an answer later.

### Step 2: Clean the text (`normalize.py`)
`analyze()` turns any spelling into the same simple tokens: Cyrillic → Latin, lower case, no accents,
abbreviations like `ул.` / `бр.` dropped, fake look-alike letters fixed (a Latin `C` inside a Cyrillic word).

```
analyze("ул. Партизански одреди бр. 15, Карпош") -> ['partizanski', 'odredi', '15', 'karpos']
```
The **same** function cleans the gazetteer, so `Partizanski odredi` and `Партизански Одреди` end up identical.

### Step 3: Search (`retrieval/` = the IR part, "Pure IR")
Every gazetteer record is turned into a small "document" with 5 fields (`fields.py`):
name, street, alias (old / Albanian names), house number, place (settlement + municipality).
Two scorers rate every record against the query:

- **BM25F** (`bm25f.py`): the classic search-engine formula. Rewards rare words that match (`odredi` is
  rarer than `15`), with per-field weights (a house-number match counts double).
- **Character n-grams** (`ngram.py`): compares 3–4 letter pieces (`par`, `art`, `rti`…), so typos like
  `Partizanki` still match.

`pure.py` mixes them: `score = 0.7 × BM25F + 0.3 × n-gram` and returns the top 50. Real top 3:

```
0.928  address  Партизански Пат 15                 (wrong street, ~10 km away!)
0.923  poi      Зегин on Булевар Партизански Одреди  (right street, no number)
0.893  poi      Стопанска Банка, Бул. Партизански Одреди 70b
```

In **Pure IR mode** the answer is simply #1. Here that is wrong: "Партизански" + "15" matched a different
street that happens to have a number 15. This is the main weakness of pure search, and the reason Hybrid
exists.

### Step 4 (Hybrid only): Understand the structure (`parse.py`)
`parse_query()` uses fixed rules (regular expressions, word lists) to cut the query into parts:

```
house number = 15    street = "ул. Партизански одреди"    municipality = Карпош    бб = no    landmark = none
```
It also recognises `бб` (no number), landmarks after `до / кај / спроти / зад` (and Albanian `pranë`…),
postcodes and phone numbers.

### Step 5 (Hybrid only): Reason with the knowledge graph (`kg.py`, `hybrid.py`)
`kg.py` loads the gazetteer into a **knowledge graph** (an RDF graph, using the `rdflib` library):
municipality → settlement → street → building/shop, each with coordinates. Questions are asked in
**SPARQL** (a query language for graphs, like SQL for databases).

`hybrid.py` picks one of three "routes" depending on what the parser found:

| Route | When | What happens |
|---|---|---|
| **address** | query has a house number | 1. find the street first (IR search on the street part only); 2. SPARQL: "objects on this street with number 15"; 3. if there is no 15, SPARQL finds the nearest lower and higher numbers on the same side of the street and we interpolate between them. It never jumps to another street. |
| **landmark** | no number, but "до/кај/… X" | IR finds the landmark (e.g. Камен мост) and the street; SPARQL: "objects on that street within 175 m of the landmark" |
| **general** | anything else (a shop name, a school…) | the IR #1, with a SPARQL tie-break when several candidates score almost equally |

If anything fails: a point on the street → the municipality centre → the city centre.

For our query: the address route finds Булевар Партизански Одреди, then **15A** on it, at
41.997922, 21.424947. Correct. Two more real examples:

```
"Партизански одреди 9999, Карпош" -> address route, number not found -> nearest existing number on that street
"кафе до Камен мост"              -> landmark route -> the landmark itself (no street was given)
```

**Rule we follow** (your decision): in Hybrid, every step that *chooses* between candidates is either IR
(the search scores) or the knowledge graph (SPARQL). Plain Python only cleans text, parses, and does maths.

### Step 6: Write the answer (`predict.py`, `io.py`)
One line per query id: `{"id": "...", "lat": 41.997922, "lon": 21.424947, "osm_id": "way/200568447"}`.
Before writing, `check_contract()` makes sure every id has exactly one valid line inside Skopje.

---

## 5. File map: what each file does

Legend: **READ** = important to understand · skim = know what it is · skip = tooling you rarely need.

### The predictor (what runs in the competition)

| File | Lines | What it does | |
|---|---|---|---|
| `src/geoloc/predict.py` | 821 | The entry point (`python -m geoloc.predict`). Reads input, loads the gazetteer (or the backup), builds indexes, runs the chosen mode, writes output. Most of its length is **safety nets** (section 7). Start with `run()`, then `_predict_all()` and `_predict_ir()`. | **READ** |
| `src/geoloc/normalize.py` | 314 | Text cleaning: script conversion, look-alike letters, abbreviations. `analyze()` is the one function everything uses. | **READ** |
| `src/geoloc/retrieval/fields.py` | 160 | Turns each gazetteer record into a 5-field search document. | **READ** |
| `src/geoloc/retrieval/bm25f.py` | 107 | The BM25F word-match scorer. | **READ** |
| `src/geoloc/retrieval/ngram.py` | 58 | The letter-piece (n-gram) scorer for typos. | skim |
| `src/geoloc/retrieval/pure.py` | 196 | Combines the two scorers; returns the top 50. The whole of "Pure IR". | **READ** |
| `src/geoloc/parse.py` | 511 | Hybrid: rule-based parser (house number, бб, landmark, municipality, street). | **READ** (top docstring first) |
| `src/geoloc/kg.py` | 783 | Hybrid: builds the knowledge graph and holds all SPARQL questions. | skim the docstring, then the SPARQL strings |
| `src/geoloc/hybrid.py` | 552 | Hybrid: the three routes and fallbacks. The top docstring explains everything. | **READ** |
| `src/geoloc/geo.py` | 212 | Maths: distance on Earth (Haversine), the score formula, house-number parsing (`15а`, `15/2`), interpolation between two numbers. | skim |
| `src/geoloc/io.py` | 183 | Reading and safely writing `.jsonl` files (one JSON object per line). | skim |
| `src/geoloc/retrieval/bm25.py`, `baseline_text.py` | 163 | The simple **baseline** (plain BM25): a reference point (0.9354) to prove the real system is better. | skip |

### Measuring

| File | What it does | |
|---|---|---|
| `src/geoloc/evaluate.py` + `scripts/evaluate.py` | The official score, plus breakdowns: per query type (K1–K7), per municipality, accuracy at 100 m / 500 m, median distance, "recall@k" (was the right answer in the top k?). | **READ** `score_from_distance` |
| `scripts/bootstrap_compare.py` | Statistics: is system A really better than B, or just luck? | skip |
| `scripts/tune_pure.py`, `tune_hybrid.py` | How the weights and margins were chosen (on training data only). | skip |
| `scripts/make_stress.py`, `make_missing_number.py`, `p5_probes.py` | Build the extra hard test sets (heavy typos; house numbers removed from the map; special cases). | skip |
| `scripts/make_real_set.py` | Turns your spreadsheet of real addresses into a test set. | skim |

### Data preparation (not in the submission)

| File | What it does | |
|---|---|---|
| `src/geoloc/gazetteer/extract.py` | Reads the OSM `.pbf` map and keeps addresses, named places (shops, schools…), streets and settlements inside the City of Skopje. | skim |
| `src/geoloc/gazetteer/boundaries.py` | Works out which municipality each point is in (from the map's boundary polygons). | skip |
| `src/geoloc/generate/*.py` | The practice-query generator: picks targets, writes them in the 7 styles K1–K7 (full address, typos, Latin, old name, бб + landmark, POI name, Albanian), removes ambiguous ones, splits into train/dev **by target** so dev answers never appear in training. One municipality (Гази Баба) is held out entirely, to imitate the "unseen municipality" in the real test. | skim `generator.py`, `splits.py` |
| `*/report.py` | Write the statistics reports in `reports/`. | skip |

### Other

| Path | What it is |
|---|---|
| `tests/` | ~650 automatic checks (`pytest`). They prove things like "80 m scores 0.968" and "a broken input line does not crash the run". |
| `Dockerfile` | Builds the submission image. Stage 1 builds the backup gazetteer from the map; stage 2 is the predictor. `--build-arg MODE=pure` gives the Pure-IR image. |
| `reports/` | Results (`results.md`), the technology declaration for the write-up, design notes, error analyses. |
| `experiments/EXPERIMENTS.md` | Log of every measured experiment. |
| `PHASES.md`, `IMPLEMENTATION_PLAN.md` | The work plan and its status. |
| `data/` | The map file (never modified), the gazetteer, the practice queries. |

---

## 6. The three modes

**Start here:** the required reference solution also exists as one short, standalone file,
`reference/geocode.py` (~240 lines, same answers as `baseline` below). Read it first: it is the whole
idea of the project in miniature (normalize → BM25 → top-1).

| Mode | Command | Uses | Dev score |
|---|---|---|---|
| `baseline` | `--mode baseline` | plain BM25 only | 0.9354 |
| `pure` | `--mode pure` | IR only (BM25F + n-grams) | 0.9786 |
| `hybrid` (default) | `--mode hybrid` | IR + parser + knowledge graph | **0.9926** |

Pure and Hybrid are the two official submissions ("Pure IR" and "Hybrid: IR + Knowledge Graph").
`reports/technology_declaration.md` lists which technology does what, for the write-up.

---

## 7. Safety nets (why `predict.py` is long)

A missing or broken output file scores **0 for everything**, so the predictor is defensive:

1. **Early answers on disk.** Before any slow work, a file with the city centre for every id is written.
   In Hybrid, the Pure answers are written next, before the knowledge graph is built. If the run is killed
   (time or memory limit), a complete file is already there.
2. **Safe writing.** Output goes to a temporary file that is then swapped in, so a half-written file never
   replaces a good one. A row that cannot be written (e.g. a broken character in an id) is skipped, not fatal.
3. **Backup gazetteer.** If the organisers' gazetteer is missing or nearly empty, the copy baked into the
   image is used.
4. **Different labels.** If their gazetteer says `highway` instead of `street`, it is mapped (`KIND_SYNONYMS`).
5. **Fallback chain.** Hybrid fails → Pure answer. Index fails → baseline. Everything fails → city centre.
6. **Honest exit code.** The program exits with 1 only if no complete output file exists (or there is no
   queries file at all), so a failed run is never reported as a success.

---

## 8. How we know it works

| Check | Command | Result now |
|---|---|---|
| Unit tests | `.venv\Scripts\python.exe -m pytest -q` | 654 fast + 12 slow pass |
| Lint | `.venv\Scripts\ruff.exe check .` | clean |
| Dev score | predict + `scripts.evaluate` (see README) | 0.9926 / 0.9786 / 0.9354 |
| Hard sets | stress, missing house numbers, held-out Гази Баба | Hybrid 0.9888 / 0.9106 / 0.9920 |
| Docker | build, run with `--network none` | same output as local, under a minute for 2,000 queries |

**Known blind spot:** all test queries are generated by our own code from the gazetteer. Real addresses
from the web (the organisers' ~150 hand-collected ones) have not been measured. See
`data/real/real_addresses_template.csv`.

---

## 9. Try it yourself (PowerShell, from the project folder)

```powershell
.venv\Scripts\Activate.ps1

# see the text cleaning
python -c "from geoloc.normalize import analyze; print(analyze('Partizanski odredi br.15, Karpos'))"

# see the parser
python -c "from geoloc.parse import parse_query; p = parse_query('кафе до Камен мост'); print(p.landmark, p.street_name)"

# run the whole predictor on the dev queries (make a folder 'in' with queries.jsonl and gazetteer\gazetteer.jsonl first)
python -m geoloc.predict --input in --output out --mode hybrid
python -m scripts.evaluate --pred out\predictions.jsonl --key data\queries\dev_key.jsonl
```

---

## 10. Glossary

| Word | Meaning |
|---|---|
| **Gazetteer** | Our list of known places with coordinates (`gazetteer.jsonl`, one place per line). |
| **OSM / PBF** | OpenStreetMap, the free world map; `.pbf` is its compressed file format. |
| **IR** (information retrieval) | Search-engine technology: rank documents by how well they match a query. |
| **BM25 / BM25F** | The standard search-engine scoring formula; the "F" version handles several fields with weights. |
| **n-gram / TF-IDF** | Comparing short letter pieces, weighting rare pieces more; tolerant of typos. |
| **Knowledge graph (KG)** | Data stored as connected facts ("building X is on street Y, which is in Карпош"). |
| **RDF / SPARQL / rdflib** | The standard format for knowledge graphs / its query language / the Python library we use. |
| **Haversine** | The formula for distance between two points on Earth. |
| **Interpolation** | Number 15 is missing, but 13 and 17 exist: put 15 halfway between them. |
| **K1–K7** | The 7 query styles (full address, typos, Latin, old name, бб + landmark, POI name, Albanian). |
| **recall@50** | How often the right answer is somewhere in the top 50 search results (ours: 0.99+). |
| **dev / train** | Practice queries for measuring (dev) vs for choosing settings (train); they never share targets. |
| **Golden hashes** | Fingerprints of the output files; identical fingerprints prove a code change did not alter any answer. |

---

## 11. Suggested reading order

1. This file.
2. `README.md` (how to build and run).
3. `src/geoloc/hybrid.py`: just the docstring at the top.
4. `src/geoloc/predict.py`: `run()` → `_predict_all()` → `_predict_ir()`.
5. `src/geoloc/normalize.py`: `analyze()`.
6. `src/geoloc/retrieval/pure.py`, then `fields.py` and `bm25f.py`.
7. `src/geoloc/parse.py` docstring, then `kg.py` docstring and one SPARQL query.
8. `reports/results.md` and `reports/technology_declaration.md`.
