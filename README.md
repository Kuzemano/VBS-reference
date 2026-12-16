# Најди ја адресата: geolocating messy Skopje addresses

Turns free-text Macedonian addresses and POI queries inside the City of Skopje into `(lat, lon)` predictions.
The challenge spec is in `Predlog.md`, the architecture in `IMPLEMENTATION_PLAN.md`, the work plan and status in
`PHASES.md`, and the final numbers in [`reports/results.md`](reports/results.md).

| Submission | Technologies | Dev score | Image |
|---|---|---|---|
| **Hybrid** (default) | IR (BM25F + char n-gram TF-IDF) + Knowledge Graph (RDF graph of the gazetteer, SPARQL) | **0.9926** | `docker build -t r1-solution .` |
| **Pure IR** | IR only | 0.9786 | `docker build --build-arg MODE=pure -t r1-solution-pure .` |
| baseline (reference) | BM25, Predlog §4.1 | 0.9354 | `--mode baseline` |

Dev is our own synthetic set (1,500 queries, K1–K7), so treat these scores as optimistic; see `reports/results.md` §4.
The declared technologies and grey areas are in [`reports/technology_declaration.md`](reports/technology_declaration.md).

## Reference solution (simple)

The reference solution our challenge requires is in `reference/`: one ~95-line file (`geocode.py`, BM25
top-1, exactly the three steps of Predlog.md 4.1), the official metric (`score.py`, ~45 lines) and a
6-line Dockerfile. See `reference/README.md`. (`--mode baseline` below is an older, slightly stronger
BM25 variant kept for the project's own comparisons.)

## Run the submission (Docker)

```bash
docker build -t r1-solution .
docker run --rm --network none --cpus 4 --memory 16g \
  -v <input-dir>:/input:ro -v <output-dir>:/output r1-solution
```

- Input: `<input-dir>/queries.jsonl` (`{"id": ..., "text": ...}` per line) and the organisers' gazetteer at
  `<input-dir>/gazetteer/gazetteer.jsonl` (also accepted: `<input-dir>/gazetteer.jsonl`, or a single `*.jsonl` /
  `*.jsonl.gz` in `<input-dir>/gazetteer/`). It is indexed at startup.
- Output: `<output-dir>/predictions.jsonl`, one line per input id: `{"id": ..., "lat": ..., "lon": ...}` plus an
  optional `osm_id`. The id keeps its JSON type.
- No network is needed at run time. ~2,000 queries take well under a minute (about 14 ms per query).
- The mode comes from `GEOLOC_MODE` (set at build time by `--build-arg MODE=hybrid|pure|baseline`); `--mode` on the
  command line overrides it.
- On Windows Git Bash, prefix `docker run` with `MSYS_NO_PATHCONV=1` and use `C:/...` paths.

Safety nets (so one bad input never zeroes a run): every id always gets exactly one valid line; a provisional
predictions file is written early (centre rows, then the Pure-IR answer before the knowledge graph is built) and
replaced atomically at the end; a failing query falls back hybrid → pure → BM25 baseline → city centre. If the
organisers' gazetteer is missing or has fewer than 1,000 usable records, a backup gazetteer baked into the image
(built from the same OSM extract during `docker build`) is used and an ERROR is logged.

## Development setup

Python 3.13.

```bash
py -3.13 -m venv .venv                     # Linux/macOS: python3.13 -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # Linux/macOS: .venv/bin/python
.venv/Scripts/python -m pip install -e . --no-deps
```

Runtime dependencies (`requirements.txt`, pinned; full lock in `requirements.lock.txt`): numpy, scipy, scikit-learn,
rapidfuzz, rdflib, pyparsing. Build-time only: osmium (pyosmium), shapely. Dev: pytest, ruff.

## Reproduce the results from a fresh clone

All steps are deterministic. Generated data goes to `data/processed/` and `data/queries/` (git-ignored). Existing
outputs are never overwritten without `--force`. In a fresh clone the only existing outputs are the tracked reports
`reports/gazetteer_stats.md` and `reports/queries_stats.md`, so steps 1 and 2 pass `--force`; they regenerate those
reports byte-identically, and `git diff --stat` afterwards should print nothing (this is itself a reproducibility
check; verified on 2026-12-16 from a fresh clone: same gazetteer, queries, reports and dev scores, 654 tests pass).
The commands below use `python` for the venv's interpreter: activate it first (`.venv\Scripts\activate` on Windows,
`source .venv/bin/activate` elsewhere) or write `.venv/Scripts/python` instead.

```bash
# 1. Gazetteer from the frozen OSM extract (SHA-256 checked, opened read-only), ~1.5 min
python -m scripts.build_gazetteer --force   # -> data/processed/gazetteer.jsonl (14,068 records, sha256 59713b90…)

# 2. Synthetic queries K1–K7, leakage-safe splits (Гази Баба held out), ~25 s
python -m scripts.generate_queries --force  # -> data/queries/{train,dev}{,_key}.jsonl (dev sha256 f46a5eba…)
git diff --stat                             # expect no output

# 3. Extra evaluation sets
python -m scripts.make_stress               # -> data/queries/stress{,_key}.jsonl (perturbed dev queries)
python -m scripts.make_missing_number       # -> data/queries/missnum{,_train}/ (house number absent from gazetteer)
#    data/handmade/ is tracked (python -m scripts.build_handmade regenerates it)

# 4. Predict and score (an input dir holds queries.jsonl + gazetteer/gazetteer.jsonl)
mkdir -p in/gazetteer && cp data/queries/dev.jsonl in/queries.jsonl && cp data/processed/gazetteer.jsonl in/gazetteer/
python -m geoloc.predict --input in --output out                 # hybrid (default); --mode pure|baseline
python -m scripts.evaluate --pred out/predictions.jsonl --key data/queries/dev_key.jsonl --group slice
```

Expected on dev: hybrid 0.9926, pure 0.9786, baseline 0.9354. Expected output sha256 prefixes:
hybrid `d3e078aa`, pure `7227c30e`, baseline `cb66ba48`.

Other tools:

| Command | Purpose |
|---|---|
| `python -m scripts.evaluate ... --recall-from <candidates.jsonl>` | candidate recall@1/10/50 (`geoloc.predict --candidates-out`) |
| `python -m scripts.bootstrap_compare --a a_pq.jsonl --b b_pq.jsonl` | paired bootstrap CI between two systems (per-query dumps from `evaluate --dump-per-query`) |
| `python -m scripts.tune_pure`, `python -m scripts.tune_hybrid --prepare --sweep all` | train-only tuning (hybrid sweep ~45 min) |
| `python -m scripts.p5_probes` | hybrid probe sets (POI names with до/кај, unnumbered streets) |
| `python -m scripts.spotcheck_gazetteer` | random gazetteer records with OSM links for a manual check |

## Tests and lint

```bash
python -m pytest -q                          # full suite (~4 min, includes the gazetteer rebuild test)
python -m pytest -q -m "not slow"            # fast suite (~1.5 min)
GEOLOC_STRICT_DATA=1 python -m pytest -q     # fail instead of skip when generated data is missing
ruff check . && ruff format --check .
```

## Repository layout

```
src/geoloc/        package: io, normalize, geo, parse, kg, hybrid, predict, evaluate,
                   gazetteer/ (OSM extraction), generate/ (query generator), retrieval/ (BM25, BM25F, n-gram, pure)
scripts/           command-line tools (above)
tests/             pytest
data/              frozen OSM PBF (tracked), handmade/ (tracked), processed/ and queries/ (generated)
reports/           design docs, tuning, error analyses, results, technology declaration
experiments/       EXPERIMENTS.md, the append-only experiment log
```

## Licence and attribution

Map data © OpenStreetMap contributors, available under the Open Database License (ODbL) 1.0
(<https://opendatacommons.org/licenses/odbl/1-0/>). The source extract is `data/macedonia-261212.osm.pbf`
(Geofabrik, 2026-12-12, SHA-256 `6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78`). Every dataset
derived from it (gazetteer, generated queries, the backup gazetteer baked into the Docker image, which carries a
`NOTICE` file) is also distributed under ODbL 1.0 with the same attribution.
