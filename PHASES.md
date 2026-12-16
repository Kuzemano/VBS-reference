# Phases

The ordered implementation plan. Total budget is about **22 h**. Architecture is in `IMPLEMENTATION_PLAN.md`.
Each phase ends with a **gate**: measurable acceptance criteria plus a `reviewer` pass. Update the status column as work lands.

| # | Phase | Est. | Owner agent | Depends on | Status |
|---|-------|------|-------------|-----------|--------|
| P0 | Setup and scoring | 0.75 h | main | – | ☑ |
| P1 | Gazetteer extraction and audit | 3.5 h | data-engineer (+ architect at start) | P0 | ☑ (user spot-check pending) |
| P2 | Query generator and leakage-safe splits | 3.0 h | data-engineer | P1 | ☑ |
| P3 | Baseline, evaluation harness and Docker skeleton | 2.5 h | ml-engineer | P2 | ☑ (M1) |
| P4 | Normalization and IR retrieval (**Pure IR submission**) | 3.0 h | ml-engineer (+ architect at start) | P3 | ☑ (M2) |
| P5 | Parser, house numbers, landmarks, fallbacks (**Hybrid**) | 3.0 h | ml-engineer | P4 | ☑ (M3) |
| P6 | LightGBM reranker (*conditional*) | 2.0 h | ml-engineer (+ architect go/no-go) | P5 | skipped (pending user) |
| P7 | Competition hardening and final Docker | 1.5 h | main + reviewer | P5 (P6 if kept) | ☑ |
| P8 | Error analysis, docs, buffer | 2.75 h | main + reviewer | P7 | ☑ |
| | **Total** | **22 h** | | | |

Milestones: **M1** valid baseline container by about hour 10 (end of P3). **M2** Pure IR submission by about hour 13 (P4).
**M3** Hybrid submission by about hour 16 (P5). Anything after M3 is improvement and polish.

Cut order if behind schedule: drop P6 first, then shrink P8, then cut K4 and K7 extras in P5. Never cut P7.

---

## P0: Setup and scoring (0.75 h)

**Tasks**
- Create the package layout from `CLAUDE.md`, `pyproject.toml` (src layout), `requirements.txt` (inference) and
  `requirements-dev.txt` (+ `osmium`, `pytest`, `ruff`, `lightgbm`). Install them and verify that `import osmium` works on Windows/Python 3.13.
- `.gitignore` for `data/processed/`, `data/queries/`, `artifacts/`, caches.
- `geoloc/io.py` (jsonl read/write, UTF-8) and `geoloc/evaluate.py` with the official metric **first**.
- `experiments/EXPERIMENTS.md` with a header template.

**Gate**
- `pytest -q` is green. The metric test reproduces the spec's worked example (80 m → 0.968, 1.4 km → 0, ≤50 m → 1),
  and a missing prediction counts as 0.

**Status (2026-12-16): done.** 81 tests green, ruff clean, reviewer GATE PASS (follow-ups I1–I5, M1–M9 fixed).
Deliberate exception: `lightgbm` is **not** in `requirements-dev.txt`; it is deferred to P6 and installed only if the
P6 go/no-go is positive. Evaluation conventions (strict id matching, duplicates = 0) are documented in `geoloc/evaluate.py`.

## P1: Gazetteer extraction and audit (3.5 h)

**Tasks**
- `architect`: confirm the boundary strategy (which `admin_level`s hold City of Skopje and the municipalities) and the
  settlement assignment before coding.
- Pass 1: boundary relations, then shapely multipolygons for Град Скопје + 10 municipalities.
- Pass 2: addresses, POIs, streets, places, each with a point (node or way-node average), all name/addr tags kept,
  municipality + settlement assigned by point-in-polygon.
- Homoglyph folding of derived fields (keep raw tags). House numbers stay strings.
- Write `data/processed/gazetteer.jsonl` (exact §3.1 schema, plus an `extra`/`tags` field if useful) and `reports/gazetteer_stats.md`:
  counts per kind × municipality, `old_name` / `name:sq` counts, records missing street/number/settlement, duplicates.

**Gate**
- Deterministic: two runs give byte-identical output.
- Counts are consistent with `Predlog.md` §3.5 (bbox: ~9.3k house numbers, ~3.5k POIs, ~1.5k street names, 40 `old_name`,
  22 `name:sq` streets). Any large deviation is explained.
- 100% of records lie inside the City of Skopje polygon and have a municipality.
- Spot-check 10 random records against openstreetmap.org (manual, user, ~10 min).
- `reviewer` pass on tag handling and coordinates.

**Status (2026-12-16): done; one manual item pending.**
- Design: `reports/p1_extraction_design.md`. Audit: `reports/gazetteer_stats.md`.
- Output: 14,068 records (address 8,199, poi 3,867, street 1,729, place 273). `gazetteer.jsonl` sha256 `59713b90…`,
  byte-identical across processes. Build time about 80 s.
- Counts vs §3.5: city counts are slightly higher than the §3.5 bbox counts. The city polygon reaches beyond the bbox,
  and `tourism` POIs are included per §3.1; both are explained in the report.
- 100% of records are inside rel 2439740 with a municipality and a settlement. 136 tests green (incl. 12 slow).
- Reviewer: GATE PASS, conditional on I1. I1 (street split by a homoglyph variant) is fixed. I3 (folding per letter
  run, safe for queries like "ул.Skopska") is fixed.
- **Deliberate exception:** the manual openstreetmap.org spot-check (user, about 10 min) has not happened yet.
  The reviewer independently re-read all 14,069 pre-fix records from the raw PBF (tags, coordinates within 0.2 m,
  municipality and settlement by its own point-in-polygon) and found no errors. Spot-check list:
  `reports/gazetteer_spotcheck.md`, plus the reviewer's flagged records: way/241986936 (centroid 517 m off the street),
  way/32905494 (Радишанска), way/172009787 (3.3 km spread), Крсте Асенов 6 (way/467467877 vs way/1356003843,
  10.9 km apart), Булевар Мајка Тереза 5 (way/175912104 vs way/374138290), node/8188519796 ("ЈЕS Pasta").
- Carried forward:
  - P2: limit K1–K3 targets to sane housenumbers (drop `бб`, `00` and free-text values) and require both street and
    number. Apply the 200 m ambiguity filter to the 94 far-apart duplicate keys. Hold out a mid-size municipality.
  - P4: K7 alias table for the 5 municipalities without `name:sq`. Runtime indexes schema fields only (no `tags`
    or `members`).
  - P5: the street fallback must use the street's geometry, not only its mean point. 9 street points lie outside
    their record's municipality, and 49 lie more than 100 m from the line.

## P2: Query generator and leakage-safe splits (3.0 h)

**Tasks**
- Split first: hold out 1 municipality (for the dev "unseen municipality" slice), then split the remaining targets by `osm_id` into train/dev. Fixed seed.
- Implement K1–K7 per §3.2: two transliteration schemes, abbreviations (`ул./бул./бр.`), 1–2 char typos, dropped parts,
  `old_name` (K4), `бб` + landmark ≤150 m unique in settlement + random preposition (K5), POI + place (K6), `name:sq` + `Rr./nr./Shkup` (K7).
- Ambiguity filter (another match more than 200 m away, so drop the query).
- Write `data/queries/{train,dev}.jsonl` (id, text only) and `{train,dev}_key.jsonl` (id, lat, lon, osm_id, ktype, edits, municipality).
- Hand-write 30–50 "realistic" queries in the style of institution websites (`data/queries/handmade.jsonl`) as a sanity set. *(User input helps here.)*

**Gate**
- Leakage test passes: there is no overlap in target `osm_id` between train and dev, and the held-out municipality never appears in train targets.
- K-type distribution reported. Manual reading of 50 random queries looks plausible.
- `reviewer` pass on leakage and realism.

**Status (2026-12-16): done.**
- First reviewer pass: GATE FAIL on C1 (K4 old names that are current streets elsewhere), C2 (chain/branch POI
  names), C3 (handmade targets were train targets). All three are fixed and the data regenerated. On rerun, the
  reviewer's check scripts report 0 for C1, C2, C3, twins and canonical duplicates.
- Splits:
  - Гази Баба is held out entirely (350 dev queries).
  - The remaining records are split by **twin group**: same street+number+municipality, plus same street+number or
    same POI name within 50 m, merged with union-find. Duplicate objects therefore never straddle train and dev.
  - Dev fraction is 14%, so dev has 1,500 queries at one per target.
- Sizes: train 15,000 queries (8,237 targets); dev 1,500 (1,150 seen + 350 held-out).
  K counts in dev: K1 280, K2 343, K3 344, K4 34, K5 234, K6 234, K7 31.
- **Deliberate deviation (K5):** §3.2 says "објект без број", but the gazetteer has only about 391 such records.
  K5 uses number-less targets first, then tops up with numbered targets rendered as "бб". Every K5 key row carries
  `target_had_number`. Number-less share: train 9%, seen 23%, held-out 98%.
- The handmade set is renamed `templated_institution` (40 queries, all dev/held-out targets). It is generated from
  the gazetteer, not collected from the web, so it is not an independent real-world check.
- Deterministic: byte-identical across processes. dev.jsonl sha256 `f46a5eba…`, dev_key `61b18e5d…`.
  340 tests green, including the strict data tests (`GEOLOC_STRICT_DATA=1`).
- Known residue (acceptable):
  - 146 of 234 dev K5 queries name a train target as their landmark. Landmarks are on the map anyway.
  - 4 coincident building/shop pairs.
  - K4 (n=34) and K7 (n=31) are small and noisy.

## P3: Baseline, evaluation harness, Docker skeleton (2.5 h)

> **Deliberate exception (2026-12-16):** the query-independent parts of P3 (`predict.py` CLI with the output contract,
> BM25 baseline, Dockerfile, container smoke test) start in parallel with P2 to get a valid container early.
> They touch no P2 files. The dev-set evaluation and the M1 gate wait for the P2 gate.

**Tasks**
- `geoloc/predict.py` CLI: `--input`, `--output`, `--mode`. It reads the queries plus the provided gazetteer and writes a line for every id.
- Reference baseline (§4.1 of the proposal): lowercase, diacritic-free Latin, strip `ул/бул/бр/улица`/punctuation, BM25 over the
  concatenated record text, top-1. BM25 is implemented on scipy sparse matrices.
- `scripts/evaluate.py`: overall score, Acc@50/100/500, median d, per-K, held-out-municipality slice, recall@k, runtime. Appends results to `EXPERIMENTS.md`.
- Minimal `Dockerfile`. Build it and run it with `--network none --cpus 4 --memory 16g` on the dev set.

**Gate (M1)**
- Baseline dev score recorded with per-K breakdown. This number is the reference `b` everything else must beat.
- Output contract enforced by `predict.py` itself: the output ids equal the input ids exactly (same JSON type, same order,
  no duplicates), every line has finite in-range coordinates, and any id that can't be placed gets the city-centre fallback.
- The container produces byte-identical predictions to a local run.

**Status (2026-12-16): done, M1 reached.**
- Reference baseline on dev v2: **b = 0.9354**. Per K: K1 .980, K2 .886, K3 .990, K4 .779, K5 .869, K6 .983, K7 .794.
  Held-out .912, templated_institution .972. Recall@1/10/50 = .789/.915/.985.
- The container (`--network none --cpus 4 --memory 16g`) gives byte-identical output to a local run (sha256 `cb66ba48…`).
  0.15 ms/query. Image about 470 MB, base image pinned by digest, dependencies locked.
- Reviewer GATE PASS. Its conditions are fixed: run-level fallback guard, contract repair, CR/BOM/UTF-16 input,
  broken-id recovery, recall@k and an `--append-experiments` harness.
- Per-K gate rule: K-types with n ≥ 230 must not drop more than 0.01; K4/K7 are judged by bootstrap CI.

## P4: Normalization and IR retrieval, Pure IR submission (3.0 h)

**Tasks**
- `architect`: review the retrieval design (fields, scorers, fusion) against baseline errors.
- Full `normalize.py`: homoglyph folding, Cyrillic → Latin, digraph collapse, diacritics, structural-token marking, municipality alias table (MK/Latin/SQ).
  Unit tests for every rule.
- Field-aware documents with aliases (`old_name`, `alt_name`, `name:sq`, `name:en`), field-weighted BM25 + char 3–4-gram TF-IDF, fusion tuned on dev.
- Report candidate recall@1/10/50 per K.

**Gate (M2)**
- Dev score clearly above baseline, and no K-type worse than baseline.
- Recall@50 reported (this sets the ceiling for P5/P6).
- `--mode pure` uses only IR ranking (checked by `reviewer` against the Pure-phase rule).

**Status (2026-12-16): done, M2 reached (commit 707aa1b).**
- Design: `reports/p4_retrieval_design.md`. Tuning (train only): `reports/p4_tuning.md`.
- **Pure IR** = BM25F + field-max char n-gram fusion; it is the default mode of the container.
- Dev v2: **0.9786** vs b = 0.9354, paired CI [+0.033, +0.054]. Every K is better (K3 and K6 CIs include 0, means
  positive). Held-out 0.9811. Recall@1/10/50 = .849/.964/.990. Stress set: 0.9719 vs 0.9192.
- Reviewer: GATE PASS. Both conditions are fixed: graceful degradation (n-gram → BM25F only → baseline ranker →
  centre) and real commit hashes in the log. The container output is byte-identical to local. A 3× gazetteer takes
  7.4 s for 2,000 queries at 671 MB peak.
- Pure-rule grey areas to declare in the submission write-up: the street-alias join on (street, municipality), the
  settlement name:sq join, the municipality exonym table and the structural drop list. None of them uses coordinates;
  rankings are invariant to coordinate shuffling.
- **Dev is no longer pristine**: design choices were prototyped on a dev snapshot. For P5/P6 go/no-go decisions, also
  use the stress set and a fresh check set.
- **Carried forward to P5 (priority order):**
  1. House number absent from the gazetteer (real-world common, never in dev). Leave-one-out on 915 dev address
     queries drops 0.990 → 0.685, and 18% of top-1 land on another street. Fix: parse the number, prefer the
     same street, interpolate. Add a "missing number" evaluation slice.
  2. K5 (Acc@50 0.21): landmark resolution plus the `near` field (hybrid only).
  3. `analyze` gaps: letter+digit glued (`Илинденска15`, `бр15`); `70а` vs `70` (emit both); `б.б.`, `б/б`;
     `ulica_N` after `ул.`/`ul.`.
  4. Place records doubling tf (name = settlement) beat same-named schools ("ОУ Гоце Делчев, Аеродром").
  5. Make the street-alias join independent of the exact `kind` labels.

## P5: Parser, house numbers, landmarks, fallbacks, Hybrid (3.0 h)

> **Decision (2026-12-16, user):** Hybrid = **IR + Knowledge Graph**, using declared technologies only (Predlog §4.2).
> IR (P4 PureRetriever) supplies candidates. The KG (rdflib graph of the gazetteer, SPARQL queries with a custom
> distance function) does hierarchy, house-number and landmark resolution. The rule-based parser is part of the KG
> approach, as in Predlog's KG row. New runtime dependency: `rdflib` (pure Python, offline). Nothing outside IR or KG
> may rank; helpers only do I/O, fixed-table transliteration and distance computation.

**Tasks**
- Rule-based parser (number formats, `бб`, landmark after `до/кај/спроти/зад`, place mentions, street remainder). Unit tests from real-looking examples.
- Resolution: exact street+number match, then same-street interpolation / nearest number, then landmark logic (K5), then soft place boost,
  then fallback chain. Distance-aware tie-breaking among near-tied candidates.
- Error analysis of the 50 worst dev queries before and after.

**Gate (M3)**
- Hybrid dev score > Pure IR dev score. Improvement on K1/K2/K5 is visible in the per-K table.
- No regression on the held-out-municipality slice or the handmade set.
- `reviewer` pass.

**Status (2026-12-16): done, M3.** Commits 1b90480 (hybrid), 8c0fa7c (review fixes), plus the default switch.
- Hybrid is now the default Docker mode (`DEFAULT_MODE = "hybrid"`). Container output on dev equals local
  (`4473268c…`), 30 s for 1,500 queries, image 470 MB. Pure (`7227c30e…`) and baseline (`cb66ba48…`) unchanged.
- Dev 0.9926 vs pure 0.9786, paired CI [+0.0096, +0.0186]. K5 .9186 → .9851, K4 .9258 → .9823, K2 .9785 → .9861.
  Held-out Гази Баба .9811 → .9920. Stress .9719 → .9881 (stress uses the dev targets, so it is not independent).
  Missing-house-number slice .6887 → .9106. Handmade identical.
- **Gate exception (recorded):** the gate asks for a visible K1 gain; dev K1 is +0.000 (already .997). The K1 gain
  shows on the missing-number slice (K1 .709 → .954), which is the failure the gate was meant to target.
- Reviewer: PASS WITH CONDITIONS on 1b90480, then CONDITIONS MET on 8c0fa7c. The medoid and same-name street ordering
  were moved into SPARQL (user rule: only IR or KG rank). Remaining Python score-fusion rules (place margin, street
  margin, landmark pair score, whole-query-POI test, tie chain) are declared grey areas in `reports/p5_hybrid_design.md`.
- Landmark radius 175 m (train optimum is 150 m, the generator's own rule; 175 m costs 0.0017 on train, chosen for
  robustness on real data). Tuning is train-only and reproducible with `python -m scripts.tune_hybrid`.
- **Dev is optimistic:** single dev failures were used for debugging (no threshold chosen on dev).
- **Carried forward to P7 (reviewer recheck, non-blocking):**
  1. I1: the "query is a POI name" test fails with an extra category word or a typo ("ресторан Кај Злате",
     "zicnica do milenium krst"): 20 of 167 probe variants worse than pure. Needs a sturdier IR-based test.
  2. I2: "ул. N" street names (`ул. 1 бр. 4а Идризово` 19 km off) — apply the `ул. N` → `улица N` rewrite to the
     parsed street, not only the IR text, or check the IR exact number first.
  3. I3: stale lines in `reports/p5_hybrid_design.md` (rule count, radius 150 → 175, TTL cap 256 → 64 MB).
  4. Optional: landmarks that are street segments (e.g. Камен мост) are excluded from the landmark route.
  **Resolved in 4d4cad3:** I1 (POI-name variants .8961 → .9540 vs pure .9401; one typo case still worse, a
  1.000 IR tie with 160 street records), I2 (`ул. N` read as `Улица N` first), I3 (doc fixed). Item 4 was tried on
  train with no gain and dropped. Dev output unchanged; stress .9881 → .9888.

## P6: LightGBM reranker, conditional (2.0 h)

**Go/no-go (architect):** proceed only if recall@50 − top-1 accuracy is still large (e.g. > 10 points) after P5.

**Tasks**
- Generate candidates for train queries, build features (§4.6 of the plan), train `lambdarank` with grouped CV by target, and save the model to `artifacts/`.
- Plug it into `--mode hybrid` behind a flag.

**Gate**
- ≥ +0.01 dev score over P5, with no loss on the held-out-municipality slice. Otherwise disable it and record why.

**Status (2026-12-16): skipped for now.** The user chose Hybrid = IR + Knowledge Graph over the "IR + KG +
traditional ML" option, and the cut order drops P6 first. Asked the user to confirm; no answer yet, so per the
autonomy instruction we went on to P7. It can still be evaluated later (dev recall@50 0.997 vs top-1 0.915).

## P7: Competition hardening and final Docker (1.5 h)

**Tasks**
- Robustness tests: empty text, malformed JSON line, duplicate ids, unknown characters, gazetteer records with missing fields, empty queries file.
- Per-query exception guard with a fallback, so every id always gets a valid line. Coordinates are validated (finite, in range).
- Runtime and memory check on 2,000+ queries inside the container (`--cpus 4 --memory 16g`). Record time per query.
- Pin dependency versions. Image size check. Deterministic output across two runs.
- `reviewer`: full competition-readiness review.

**Gate**
- All robustness tests pass. Runtime well below 1 h (target < 5 min). Image < 2 GB. Reviewer reports no critical issues.

**Status (2026-12-16): done.** Commit 99060fa. Reviewer readiness review: PASS WITH CONDITIONS, no critical findings.
Conditions F1–F4 fixed and verified by the main session:
- F1 surrogate id `q\ud800x` → all rows, exit 0; atomic write; provisional file (centre rows, then the pure answer)
  before the KG build.
- F2 relabelled kinds give byte-identical output.
- F3 no gazetteer → baked backup (sha 59713b90…, built from the SHA-checked PBF in the image) → dev 0.9926.
- F4 `--build-arg MODE=pure` image → 7227c30e.
- Hostile input set: 1,522/1,522 recoverable ids, all valid, exit 0. 3,000 queries in the container ≈ 39 s, peak
  RSS 524 MB; 3× gazetteer ≈ 101 s, 1.35 GB. Image 478 MB. Clean `--no-cache` build 90 s. Output identical across
  runs, hash seeds and CPU/memory limits. 642 fast tests (strict data), ruff clean.
- Hybrid dev sha is now `d3e078aa…` (coordinates rounded to 7 decimals; scores unchanged).
- Open for P8: README build/run/reproduce section (F5); grey-area list for the write-up (reviewer list: P1–P5 for
  Pure, H1–H11 for Hybrid); final reviewer pass before submission.

## P8: Error analysis, documentation, buffer (2.75 h)

**Tasks**
- Final results table (baseline vs Pure vs Hybrid, per K, held-out slice, handmade set) in `reports/results.md`.
- `README.md`: how to build, run and reproduce, with ODbL attribution.
- Remaining time goes to the highest-value fix from the error analysis. If we are also the publisher: `gazetteer.ttl` + DCAT-AP metadata.

**Gate**
- A fresh clone, following the README, reproduces the final dev score.

**Status (2026-12-16): done.** Commits 9c88dce (results), 0fe8904 (README, technology declaration), eba1828 (final-review
fixes).
- Fresh clone + new venv following the README: gazetteer 59713b90, dev f46a5eba / key 61b18e5d, tracked reports
  regenerated byte-identically (empty `git diff`), dev hybrid / pure / baseline 0.9926 / 0.9786 / 0.9354 with the
  expected hashes, 654 tests (slow included, strict data) pass.
- Final reviewer gate: READY WITH CONDITIONS, no critical findings. Conditions fixed and verified in the container:
  single bind-mounted output file (EBUSY on rename) → in-place copy, 1,500 lines; read-only `/output` → explicit
  error and exit 1; `--build-arg MODE=pur` → build fails. Image env checked: `r1-solution` GEOLOC_MODE=hybrid
  (d3e078aa), `r1-solution-pure` GEOLOC_MODE=pure (7227c30e). Image 478 MB.
- Deliverables: `reports/results.md`, `reports/technology_declaration.md` (grey areas P1–P6, H1–H11), README.
- Not done (optional per plan): organiser-style `gazetteer.ttl` + DCAT-AP metadata (only if we are the publisher).
- **Still open, needs the user:** manual gazetteer spot-check; 30–50 real hand-collected Skopje addresses (the
  organisers' real ~150-query subset is the main unmeasured risk); P6 decision.
