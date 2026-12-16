# P4 Pure-IR retrieval design (architect review, 2026-12-16)

Accepted by the main session, with one change: the `near` field is **not** part of `--mode pure`; it moves to P5 hybrid.
The architect's prototype numbers below come from a snapshot of dev taken mid-regeneration. They are guidance, not
results. Real numbers come from the final P2 dev set and go in `experiments/EXPERIMENTS.md`.

## Baseline error analysis (old dev, b = 0.9170, 124.5 score points lost)

- By K: K2 44.7%, K5 19.9%, K4 14.0%, K6 6.6%, K1 5.5%, K7 5.1%, K3 4.2%.
- By cause:
  - **Wrong street (46%)**, nearly all K2 typos and truncations: a misspelled word gets no BM25 match. This includes
    village "Улица N" streets, which win because the baseline deletes "улица" and the street name becomes a bare number.
  - **A street record beats the address (12.8%)**: concatenating the record text gives tf=2 for the street.
  - **K5 picks a far same-street address (12.3%)** or the landmark itself (5.8%).
  - **K4 (14%)**: `old_name` exists only on street records.
  - **K7**: `name:sq` exists only on street records.
- Baseline recall (id or a candidate within 50 m) at 1/10/50: 0.756 / 0.907 / 0.981. Ranking is the problem, not recall.

## Design

### Normalization

One `analyze()` in `geoloc/normalize.py`, used for both gazetteer and queries:

1. NFC, `fold_homoglyphs`, lowercase, strip diacritics, collapse digraphs, Cyrillic→Latin. Move the logic of
   `baseline_text.to_ascii_latin` into `normalize.py`. `baseline_text` now simply imports `normalize.ascii_fold` (the simplification pass; the baseline output is unchanged).
2. Glue a number to its letter suffix: `15 а` / `15а` → `15a`.
3. Split on non-alphanumerics.

Structural tokens:

- **Deleted on both sides:**
  - `ул/улица/ul/ulica/rr/rruga`
  - `бр/број/br/broj/nr/no`
  - `општина/opstina/opshtina/komuna`
  - the prepositions `до/кај/спроти/зад/do/kaj/sproti/zad` and Albanian `pranë/afër/përballë/prapa/te`
  - `адреса/седиште`
  - `бб/bb`: keeping it costs K5 −0.014.
- **Canonicalised and kept:** `бул/булевар/bul/blvd/bulevardi` → `bulevar`; `shkup/skup` → `skopje`;
  `кеј`/`плоштад`/`sheshi` each map to a single form.
- **Join rule:** `улица N` also emits the token `ulica_N`, on both sides. This covers numbered village streets,
  e.g. "Улица 14 12".

### Documents (schema fields only, never `tags`/`members`)

| field | content |
|---|---|
| `name` | `names.name`. Empty for street records, and empty for addresses whose normalized name equals `street + hn` or is missing |
| `street` | `street`, or `names.name` for street records |
| `alias` | every other `names.*` value, plus street aliases (`old_name`, `name:sq`, `alt_name`, …) copied from street records joined on (normalized street, municipality). Drop an alias whose normalized form equals the name, the street or an earlier alias (dedup alone is worth +0.020) |
| `hn` | the analyzed house number (`housenumber` may also be an int) |
| `place` | settlement + municipality, plus a fixed MK/Latin/SQ municipality alias table (Qendër, Çair, Karposh, Kisella Vodë, Gjorçe Petrov, Shuto Orizarë/Shutkë, Gazi Babë, Butel, Saraj, Aerodrom), plus `name:sq` of place records whose name equals the settlement |

- Records with an unknown `kind` are treated as POIs.
- Missing fields become empty; nothing ever crashes.

### Scorers

1. **BM25F** in a single sparse matrix:
   - pseudo-tf = `Σ_f w_f·tf_f/(1−b+b·len_f/avg_f)`, one saturation `(k1+1)tf/(tf+k1)` × idf;
   - k1=1.2, b=0.75; weights name=street=1 (tied), alias=1, hn=2, place=2.
   - Do **not** sum separate per-field BM25 indexes: the prototype scored 0.85 that way.
2. **Field-max char 3–4-gram TF-IDF cosine**:
   - `char_wb` (3,4), sublinear tf, one matrix each for name, street and alias; a document scores the max of the three.
   - The query side uses its alphabetic tokens only, transformed in a batch.
   - Concatenated text is not used: it dilutes a POI's street n-grams.
3. **Fusion:** `f = (1−α)·bm/max(bm) + α·ng/max(ng)`, α = 0.2.
   - Ties go to gazetteer row order. If both maxima are 0, use the fallback centre.
   - Return the top 50 with component scores.
   - RRF is rejected: it lost 0.05–0.09.

### Tuning protocol

- Train sample only (3k queries, two seeds). Grid hn∈{1,2,3} × place∈{.5,1,2} × alias∈{.5,1} × α∈{.1,.2,.3}.
- Pick the middle of the flat region. Keep weights coarse and tied.
- Dev is evaluated once, for go/no-go.

### Pure-rule classification

| Pure-OK | Not in `--mode pure` (P5 hybrid) |
|---|---|
| fixed-table normalization, transliteration, alias tables | **`near` field** (POI names within 150 m added to documents): decided by the main session, hybrid only |
| BM25F, n-gram scorer, their linear fusion | query slot parsing (number → hn), landmark resolution, distance filters |
| index-time document expansion from schema fields (street-alias join, no distance) | house-number interpolation, street-geometry fallback |
| hn as a field; weights tuned on train | hard place filters, medoid / expected-loss tie-breaking, rapidfuzz rescoring, LightGBM |

### Prototype ladder (snapshot dev; guidance only)

| step | dev | notes |
|---|---|---|
| baseline | 0.9354 | handmade 0.9719 |
| A: BM25F fields + hn | 0.9330 | not enough alone |
| B: + alias dedup, address name clear | 0.9531 | K1 .998, K7 .88 |
| C: + street-alias propagation | 0.9598 | K4 .82→.94, K7 →1.0 |
| D: + field-max n-gram, α=.2 | **0.9788** | K2 .90→.98; recall@1/10/50 = .851/.963/.994; 1.3 ms/query |
| (E: near field) | 0.9835 | hybrid only |

## Measurement and guards

- Report per K and per slice: score, Acc@k, median distance, recall@1/10/50, handmade score, runtime.
- Report a **paired bootstrap CI vs baseline**. The standard error of one config's dev score is about 0.003, so a
  difference under 0.004 is noise unless the paired test says otherwise.
- **Stress dev**: a perturbation script that shares no code with the generator. It applies word-order swaps,
  removing the city, glued "ул.Скопска", ALL CAPS, quote styles, "Адреса:"/"Седиште:" prefixes, mixed
  abbreviations, and a wrong or missing municipality. Every config runs on it.
- Ask the user for 30–50 genuinely real institution addresses. The handmade set is generated from the gazetteer, so
  it is not independent.
- Expected residual after D: 58% of the loss is K5 and 18% is K2, which is P5 territory. The best candidate in the
  top 10 loses only 4.5 of 1,500 points, so the P6 LightGBM case looks weak on generated data.
