# Implementation Plan: Најди ја адресата

Architecture and development strategy for geolocating messy Macedonian addresses in the City of Skopje.
Challenge spec: `Predlog.md`. Ordered work items and time budget: `PHASES.md`.

## 1. Goals and priorities

Budget: **about 22 hours**. Priorities, in order:

1. **A working, valid submission early.** A Docker image that reads `/input` and writes a line for every id
   should exist by about hour 9, even if it only runs the BM25 baseline.
2. **Measurable improvement.** Every component is judged against the dev set with the official metric,
   broken down by query type (K1–K7) and candidate recall@k.
3. **Competition readiness.** Offline, deterministic, robust to malformed input, well inside the time and memory limits.
4. Sophistication only where the numbers justify it (LightGBM reranker is conditional; no LLM in the critical path).

## 2. What exists today

| Item | State |
|------|-------|
| `Predlog.md` | Full challenge proposal (task, data, generator rules, metric, Docker limits) |
| `data/macedonia-261212.osm.pbf` | Frozen OSM extract, 30 MB, SHA-256 matches the proposal (`6e1bcea4…`) |
| `.claude/agents/*` | 4 subagents (frontmatter fixed: leading blank line + CRLF removed) |
| Code, gazetteer, queries, tests | **None.** Everything below is still to build |
| Environment | Python 3.13, shapely 2.2, scikit-learn 1.10, rapidfuzz, numpy, pandas, Docker 28. **Missing:** `osmium` (pyosmium), `pytest`, `lightgbm`, `ruff` |

**Key consequence:** there is no published train/dev set in the repo, so we build our own gazetteer
and our own generator that follows the published rules (§3.2). If the official gazetteer or train set becomes
available, it **replaces** ours. All code must therefore read the official gazetteer schema (§3.1) and not
our internal formats.

## 3. System overview

```
                 BUILD TIME (dev machine)                               RUN TIME (Docker, offline)
 ┌───────────────────────────────────────────────┐        ┌────────────────────────────────────────────────┐
 │ PBF ──pyosmium──► raw objects                  │        │ /input/gazetteer/gazetteer.jsonl                │
 │      + admin boundaries (shapely)              │        │        │ load + normalize + index (seconds)     │
 │      ──► gazetteer.jsonl (official schema)     │        │        ▼                                        │
 │      ──► reports/gazetteer_stats.md            │        │ /input/queries.jsonl                            │
 │                                                │        │   → normalize → parse (street, no., place,      │
 │ gazetteer ──split by target──► generator K1–K7 │        │      landmark)                                  │
 │      ──► train / dev queries + answer keys     │        │   → retrieve top-K candidates (BM25 + n-gram)   │
 │                                                │        │   → resolve (house no., landmark, hierarchy)    │
 │ train ──► (optional) LightGBM reranker model   │        │   → [optional LightGBM rerank]                  │
 │                                                │        │   → coordinates + fallback chain                │
 └───────────────────────────────────────────────┘        │ /output/predictions.jsonl (one line per id)     │
                                                           └────────────────────────────────────────────────┘
```

The runtime pipeline rebuilds its indexes from whatever gazetteer it is given. With ~14k records this takes
seconds, which removes any risk of a mismatch between our gazetteer and the organizers' version.

## 4. Components

### 4.1 Gazetteer builder (`geoloc.gazetteer`, build time)
- Two-pass `pyosmium` extraction. Pass 1: admin boundary relations + their member ways/nodes. Pass 2: tagged nodes and ways.
  Use the location cache for way geometry.
- **Boundaries:** City of Skopje + its 10 municipalities (Аеродром, Бутел, Гази Баба, Ѓорче Петров, Карпош, Кисела Вода,
  Сарај, Центар, Чаир, Шуто Оризари). Assemble the multipolygons with shapely. The `admin_level` values must be checked in the
  data, not assumed. Settlements come from `place=*` nodes (nearest or containing).
- **Kinds** (§3.1): `address` (`addr:street` + `addr:housenumber`), `poi` (`amenity/shop/office/tourism/healthcare/public_transport`
  + `name`), `street` (`highway` + `name`), `place` (`place=*`, municipalities).
- Point = node location, or the average of the way's nodes (as the spec says). Keep all `name:*`, `old_name`, `alt_name`, `addr:*`.
- Fold mixed-script values (`Cкoпje` → `Скопје`) in derived fields. Keep the original values too.
- Output exactly the `gazetteer.jsonl` schema from §3.1. Write a stats report and compare its counts with §3.5
  (≈9.3k addresses and ≈3.5k POIs in the bounding box; the official boundary will give somewhat fewer).
- `gazetteer.ttl` (GeoSPARQL) is **optional** and only needed if we are also the dataset publisher (see §8).

### 4.2 Query generator (`geoloc.generate`, build time)
- Implements K1–K7 from §3.2: transliteration (two Latin schemes), abbreviations, 1–2 character typos, dropped parts,
  `old_name`, landmark ≤150 m and unique in its settlement with a random preposition, `name:sq` plus Albanian street and place words.
- **Splits before generation:** hold out 1 municipality entirely for dev (this mimics the unseen-municipality test),
  then split the remaining targets by object ID into train and dev. Fixed seeds.
- Ambiguity filter: drop a query if a second object more than 200 m away matches the same description.
- Answer keys are stored apart from the queries (`id, lat, lon, osm_id, ktype, edits`).
- Target sizes: train ~15k, dev ~1.5k (dev is the decision set; train feeds only the reranker).
- **Generator bias risk:** our generator is only an approximation of the organizers' generator, and the real subset is
  hand-written. To limit overfitting, write a small hand-made "realistic" set of 30–50 queries as a sanity check.

### 4.3 Normalization (`geoloc.normalize`, shared by gazetteer and queries)
1. Unicode NFC, lowercase.
2. Homoglyph folding per token: if a token is mostly Cyrillic, map Latin look-alikes to Cyrillic, and the reverse for mostly Latin tokens.
3. Transliterate to **diacritic-free Latin**: Cyrillic per fixed table (ж→z, ш→s, ч→c, ќ→k, ѓ→g, џ→dz, ѕ→dz, љ→lj, њ→nj),
   then collapse official digraphs (dzh→dz, zh→z, sh→s, ch→c, kj→k, gj→g), Latin diacritics (š č ž ć ǵ ḱ ë ç → base).
   This is lossy, which is fine because the same function is applied on both sides.
4. Mark rather than delete structural tokens: `ул/улица/rr/rruga`, `бул/булевар/bul/blvd`, `бр/nr/no`, `бб/bb`
   (= no number), prepositions `до/кај/спроти/зад` (Latin forms too), and city tokens `скопје/skopje/shkup`.
5. Alias dictionaries: municipality names in MK / Latin / Albanian (Qendër, Çair, Karposh, Kisella Vodë, Gjorçe Petrov,
   Shuto Orizarë, ...), common shortenings (Партизански → Партизански одреди is handled by retrieval, not by rules).

### 4.4 Retrieval (`geoloc.retrieval`), the Pure IR core
- Documents: one per gazetteer record, with **fields** name / street / housenumber / settlement / municipality / aliases
  (`old_name`, `alt_name`, `name:sq`, `name:en`), all normalized.
- Two scorers, both built on scipy sparse matrices (no slow per-document Python loops):
  - **Word BM25**, field-weighted (house number gets its own exact-token field).
  - **Character n-gram (3–4) TF-IDF cosine**, robust to typos and transliteration leftovers.
- Fusion: weighted score sum or Reciprocal Rank Fusion, tuned on dev. Output top-K (K≈50) candidates with scores.
- Measure **candidate recall@1/10/50**: the target `osm_id` is in the top-K, or any candidate lies within 50 m of it.
- This alone is the **Pure IR submission** (top-1 coordinates).

### 4.5 Parser + resolution (`geoloc.parse`, `geoloc.geo`), hybrid layer
- Rule-based parser: extract the house number (incl. `15а`, `15/2`, `бр. 15`, `nr. 5`), `бб` flag, landmark phrase after a
  preposition, settlement/municipality mentions, and the street remainder.
- Resolution logic, in order:
  1. Street + number: retrieve street-name matches, then the exact address with that housenumber on that street.
  2. Number missing in gazetteer: **interpolate** between the nearest lower and higher numbers on the same street
     (same parity first), or take the nearest number.
  3. Landmark (K5): resolve the landmark POI (unique in settlement), then the best street match within ~200 m of it.
     If the street can't be resolved, the landmark location itself (≤150 m from the target, score ≥ 0.89).
  4. Place filter: a candidate in the mentioned municipality or settlement is preferred. This is a soft boost, because
     queries may name the city only.
  5. Fallback chain: street centroid, then municipality centroid, then Skopje centre. Never emit an empty line.
- Distance-aware choice: when the top candidates disagree, prefer the point that minimizes expected loss (e.g. the medoid
  of near-tied candidates), because the metric gives partial credit up to 1 km.

### 4.6 Reranker (`geoloc.rank`), conditional
- Only built if the gap between candidate recall@50 and top-1 accuracy remains large after Phase 5.
- LightGBM `lambdarank` on train queries. Features: BM25 and n-gram scores and ranks, street fuzzy similarity (rapidfuzz),
  exact and near house-number match, place match, record kind, distance to the parsed landmark, alias source (old_name / sq).
- Kept only if it improves the dev score by ≥ 0.01 without hurting the held-out-municipality slice.

### 4.7 Evaluation (`geoloc.evaluate`)
- Official `s(d)` with Haversine, mean score, Acc@50/100/500, median d, per-K breakdown, held-out-municipality slice,
  candidate recall@k, runtime per query. Missing or invalid lines count as 0, exactly like the official scorer.
- One command produces a markdown table, which gets appended to `experiments/EXPERIMENTS.md`.

### 4.8 Packaging
- `Dockerfile` on `python:3.13-slim`. Copy `src/` and `artifacts/`, install inference requirements, `ENTRYPOINT python -m geoloc.predict`.
- Robustness: skip/repair malformed JSON lines, empty text, missing gazetteer fields. A per-query try/except falls back to the city centre.
- Expected footprint: well under 1 GB of image and 2 GB of RAM; runtime of seconds to minutes for 2,000 queries.

## 5. Submissions

| Submission | Pipeline | Purpose |
|-----------|----------|---------|
| **Pure IR** | normalize → field BM25 + char n-gram fusion → top-1 | Satisfies the Pure-phase rule (only IR ranks) |
| **Hybrid** | + parser, house-number resolution/interpolation, landmark geo logic, hierarchy filter, (optional) LightGBM | Best score |

Both share one codebase and are chosen with a flag (`--mode pure|hybrid`) so there is a single image to maintain.

## 6. Deliberately out of scope (unless time remains)

- **LLM parsing**: no network at test time, CPU only, and small local models are weak at Macedonian. A rule-based parser covers the
  generator's patterns. Revisit only after everything else is done.
- **Dense / bi-encoder retrieval**: try it only if error analysis shows misses that character n-grams can't catch
  (semantic paraphrases). The generated noise is mostly orthographic, where n-grams are strong.
- **GNN**: out of scope.
- ~~Full RDF/SPARQL pipeline~~: **reversed on 2026-12-16 by user decision.** The Hybrid must be built from declared
  technologies (Predlog §4.2), so it is **IR + Knowledge Graph**: rule-based parsing, an rdflib graph of the gazetteer
  (from `gazetteer.ttl` when present, else built from jsonl), and SPARQL resolution of hierarchy, house number and
  landmark radius, with a custom GeoSPARQL-style distance function. See PHASES.md P5.
- Extending beyond Skopje (§7 of the proposal).

## 7. Risks and mitigations

| Risk | Impact | Mitigation |
|------|--------|-----------|
| Our generator ≠ organizers' generator / real subset | Overfit dev, lower test score | Follow §3.2 literally; hand-written sanity set; avoid rules keyed to our own noise patterns |
| Official gazetteer differs from ours | Wrong IDs/points | Index the provided gazetteer at runtime; code only against the §3.1 schema |
| Boundary / municipality assignment errors in OSM | Wrong place filters, held-out split | Audit counts per municipality; place filter is a soft boost, not a hard filter |
| Long streets with one centroid | Street fallback far from target | Prefer address-level evidence (interpolation, nearest number) over the street centroid |
| Duplicate / near-duplicate objects | Ambiguous top-1 | Distance-aware tie-breaking (medoid of tied candidates) |
| Windows vs Linux differences (encoding, paths) | Container fails | UTF-8 everywhere, pathlib, test the container early (Phase 3) |
| Time overrun | Incomplete submission | Walking-skeleton Docker in Phase 3; Phase 6 is optional and serves as the time buffer |

## 8. Open questions for the user

1. **Role:** are we only *solving* the challenge, or also *publishing* it (gazetteer + `.ttl`, DCAT-AP metadata, real
   subset, reference solution)? The current plan builds what a solver needs. Publisher deliverables would take an extra 2–4 h.
2. Are official train/dev/gazetteer files available or expected? If so, Phase 1–2 shrink to "load and validate".
3. Is the Pure-IR submission required, or only the best (hybrid) score?
