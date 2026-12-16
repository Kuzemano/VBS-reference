# CLAUDE.md

Project guide for Claude Code. Read this first in every session.

## Project in one paragraph

**"Најди ја адресата"**: geolocate messy, free-text Macedonian addresses and POI queries inside the
City of Skopje (10 municipalities). Each query is turned into a `(lat, lon)` prediction. The full challenge
spec is `Predlog.md` (in Macedonian). The preferred technology is **information retrieval (IR)**:
find candidate objects in a gazetteer (~14k objects built from OpenStreetMap) and rank them.
Planning docs: `IMPLEMENTATION_PLAN.md` (architecture) and `PHASES.md` (ordered work plan + status).

## Hard constraints (from `Predlog.md` §2, §5, §6)

| Item | Value |
|------|-------|
| Input | `/input/queries.jsonl`: `{"id": "...", "text": "..."}`, one per line |
| Gazetteer at runtime | `/input/gazetteer/gazetteer.jsonl` (+ `.ttl`), supplied by the organizers. **Index it at startup; never rely only on our own extraction.** |
| Output | `/output/predictions.jsonl`: `{"id": "...", "lat": .., "lon": ..}`; optional `"osm_id"` (not scored) |
| Every input id | must get exactly one output line with valid coordinates; a missing or invalid line scores 0 |
| Metric | Haversine `d`; `s = 1` if `d ≤ 50 m`, linear down to `0` at `1000 m`. Final score = mean `s`. Also report Acc@100, Acc@500, median d, per query type K1–K7 |
| Runtime | `docker run --network none --cpus 4 --memory 16g`; ≤ 1 h for ~2,000 queries (aim for < 5 min) |
| Image | ≤ 15 GB; all models baked in; **no network at inference** |
| Source map | `data/macedonia-261212.osm.pbf`, SHA-256 `6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78`. Never modify or overwrite it |
| Licence | OSM data is ODbL 1.0, so derived data must carry "© OpenStreetMap contributors" |
| Pure phase rule | In a "Pure IR" submission only the IR component may rank candidates. Helper code may do I/O, fixed-table transliteration and distance computation, but must not rank |

## Query types (generator spec, `Predlog.md` §3.2)

K1 full address · K2 typos/abbreviations/missing parts · K3 Latin script (official `zh/sh/ch/kj/gj/dzh` or
diacritic-free) · K4 old street name (`old_name`, small) · K5 `бб` + landmark ("до/кај/спроти/зад X", landmark ≤150 m
and unique in settlement) · K6 POI name + place · K7 Albanian (`name:sq`, `Rr.`, `nr.`, `Shkup`, small).
Ambiguous queries (two matches more than 200 m apart) are discarded by the generator.
The test set includes **1–2 municipalities unseen in training** and a **hand-collected real subset (~150)**.

## Repository layout (target; created in Phase 0)

```
src/geoloc/            Python package (all logic lives here)
  io.py                jsonl read/write, gazetteer schema
  normalize.py         script folding, transliteration, abbreviations
  gazetteer/           OSM extraction (pyosmium + shapely), boundaries
  generate/            synthetic query generator K1–K7, splits
  parse.py             rule-based query parser (street, number, place, landmark)
  retrieval/           BM25 / char n-gram TF-IDF indexes
  rank/                features + optional LightGBM reranker
  geo.py               haversine, house-number interpolation
  predict.py           entrypoint: /input -> /output
  evaluate.py          official metric + breakdowns + candidate recall
scripts/               thin CLI wrappers (build_gazetteer, generate_queries, evaluate, ...)
tests/                 pytest
data/                  raw PBF (tracked); data/processed/, data/queries/ (generated, git-ignored)
artifacts/             trained models / cached indexes (git-ignored)
reports/               gazetteer stats, error analyses
experiments/EXPERIMENTS.md   append-only experiment log
```

## Coding conventions

- Python 3.13 (Docker uses the same version). Type hints on public functions. Format/lint with `ruff`.
- **Windows dev machine:** always use `open(..., encoding="utf-8")`. Write JSON with `ensure_ascii=False`.
  Use `pathlib`. No absolute Windows paths in code. Input and output dirs come from CLI args or env vars
  (defaults `/input`, `/output`).
- **House numbers are strings** ("15", "15а", "15/2", "бб"). Parse them into (numeric part, suffix) only for comparison.
- **Apply the same normalization to gazetteer and queries.** Normalization can be lossy as long as it is symmetric.
- Fold mixed-script homoglyphs (Latin `C,o,p,e,a,x,j,y` inside Cyrillic words) **before** transliteration
  ("Cкoпje" → "Скопје" → "skopje").
- Determinism: fixed seeds everywhere, sorted iteration over dicts and sets when it affects output, no time-dependent behaviour.
- Never invent coordinates or addresses. Every prediction must trace back to a gazetteer object,
  an interpolation between gazetteer objects, or a documented fallback (street, then municipality, then city centroid).
- No leakage: split by **target object** (and by held-out municipality) **before** generating query variants.
  Dev and test targets never appear in training queries.
- Cache expensive steps (gazetteer extraction, indexes) under `data/processed/` or `artifacts/`. Rebuild with one command.
- Inference dependencies stay minimal (numpy, scipy, scikit-learn, rapidfuzz, optional lightgbm). `pyosmium` is build-time only.
- Tests: `pytest -q`. Every module gets unit tests for its tricky cases (transliteration, homoglyphs, house-number parsing,
  metric worked example: 80 m → 0.968).
- Simple before complex: a new component is kept only if it improves dev score. Record every result in `experiments/EXPERIMENTS.md`
  (date, commit, config, overall score, per-K score, recall@k, runtime).

## Common commands (filled in as phases land)

```bash
pip install -r requirements-dev.txt
python -m scripts.build_gazetteer       # PBF -> data/processed/gazetteer.jsonl + reports/gazetteer_stats.md
python -m scripts.generate_queries      # gazetteer -> data/queries/{train,dev}.jsonl (+ keys)
python -m geoloc.predict --input <dir> --output <dir>
python -m scripts.evaluate --pred <predictions.jsonl> --key <key.jsonl>
pytest -q
docker build -t r1-solution . && docker run --rm --network none --cpus 4 --memory 16g -v <in>:/input:ro -v <out>:/output r1-solution
```

## Using the subagents (`.claude/agents/`)

The main session is the orchestrator. It owns `PHASES.md` status and delegates focused work:

| Agent | Model | Use it for |
|-------|-------|------------|
| `architect` | opus | Start of a phase that involves a design decision (P1 boundaries/schema, P4 retrieval design, P6 go/no-go on LightGBM). Reviews the plan, not code style |
| `data-engineer` | sonnet | P1 gazetteer extraction and audit, P2 query generator and splits |
| `ml-engineer` | sonnet | P3 baseline + evaluation harness, P4 normalization/retrieval, P5 parser/geo heuristics, P6 reranker |
| `reviewer` | opus | **Gate at the end of every phase** before it is marked done, and before the final Docker submission |

Rules:
- One agent per focused task. Give it the phase ID from `PHASES.md`, the exact deliverables and the acceptance gate.
  Don't spawn agents for trivial edits; the main session handles those directly.
- Agents report in the format defined in their own file. The main session checks the claims (rerun the metric/tests)
  before updating `PHASES.md`.
- The reviewer does not rewrite code. Its findings are fixed by the owning agent or the main session.
- Don't start a phase until the previous phase's gate has passed, or a deliberate exception is recorded in `PHASES.md`.

## Current status

P0–P5, P7 and P8 done (2026-12-16); P6 (LightGBM) skipped pending the user's decision. Default Docker image =
Hybrid (IR + knowledge graph), dev 0.9926; `--build-arg MODE=pure` = Pure IR, dev 0.9786. Results:
`reports/results.md`; declared technologies and grey areas: `reports/technology_declaration.md`; status and open
items: `PHASES.md`. Rule: in Hybrid, only IR or KG/SPARQL may rank or select.
