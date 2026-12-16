# P5 tuning (train only)

Hybrid = IR candidates + a knowledge graph queried with SPARQL (`src/geoloc/hybrid.py`, `src/geoloc/kg.py`).
Every constant below was chosen on **train-derived** data. Dev, stress, the templated handmade set and the dev
`missnum` slice were looked at only after the constants were fixed (dev was also used for debugging single failures,
never for choosing a threshold; so it is no longer pristine, which is why stress and `missnum` are reported too).

## Tuning sets (all from `data/queries/train*`, none touches dev targets)

| name | content | n |
|---|---|---|
| `train3k` | random sample of `train.jsonl` (seed 11), all K types | 3,000 (K1 558, K2 701, K3 665, K4 86, K5 466, K6 461, K7 63) |
| `train_K5` | K5 queries of a train sample (seed 12) | 508 |
| `train_stress` | `scripts/make_stress` applied to `train.jsonl` (seed 20261217), sample seed 21 | 2,500 |
| `missnum_train` | `scripts/make_missing_number` on train K1-K3 (target and exact duplicates removed from the gazetteer) | 600 |

Grids are coarse on purpose and a value is taken from the middle of a flat region. Scores are mean `s`.

## Constants and the evidence for them

### Landmark radius (GeoSPARQL `geof:distance` filter around the landmark), `train_K5`, n=508

| radius (m) | medoid | nearest | landmark point only |
|---|---|---|---|
| 80 | .9352 | .9340 | |
| 100 | .9488 | .9459 | |
| 125 | .9624 | .9586 | |
| **150** | **.9844** | .9780 | |
| 175 | .9830 | .9776 | |
| 200 | .9796 | .9773 | |
| 250 | .9712 | .9773 | |
| 400 | .9454 | | |
| none (return the landmark itself) | | | .9384 |

Chosen: **150 m, medoid**. The optimum is sharp and sits exactly at the generator's rule (landmark within 150 m of the
target, `Predlog.md` 3.2); 175 m is within 0.0014. This is the radius sensitivity requested (150 / 250 / 400 m:
.9844 / .9712 / .9454). The real test is hand-written in part, so the optimum may be wider there; 150 m is what the spec says.

### Street margin (the IR top-1 record's street may trail the best street-only match by this much)

| margin | train3k | train_stress | missnum_train |
|---|---|---|---|
| 0.15 | .9816 | .9816 | .9259 |
| 0.30 | .9893 | .9872 | .9219 |
| **0.45** | **.9903** | **.9880** | .9219 |
| 0.60 | .9879 | .9856 | .9206 |

(The 0.30/0.45 rows are from the final code with `tie_eps` 0.05. The 0.15/0.60 rows were measured one step earlier,
before the hard municipality filter on same-named streets was removed, and are shown for shape only.) Chosen **0.45**: a typo in the street name makes the street-only match
unreliable, so an exact-number record of the IR top-1 street is accepted unless its street is clearly worse.

### Near-tie epsilon for the medoid (expected-loss choice among near-tied IR candidates)

| eps | train3k | train_stress | missnum_train |
|---|---|---|---|
| 0.02 | .9871 | | .9146 |
| **0.05** | **.9903** | .9880 | .9219 |
| 0.10 | .9893 | .9877 | .9250 |

Chosen **0.05** (0.10 gains 0.003 on `missnum_train` and loses 0.001 on `train3k`; no reason to prefer it).
Medoid off: `missnum_train` -0.002.

### Street entity: name + settlement + spatial gap

The brief asked for `onStreet` "via normalized street name + municipality". Measured on train, splitting a street by
municipality hurts: long streets (boulevards) cross municipality borders, so the neighbour numbers needed for
interpolation sit under another entity. A street entity is therefore one normalised name inside one **settlement**,
split where two stretches are further apart than a gap (two different streets with the same name). The municipalities
of the members are attached to the entity (`gz:inMunicipality`, several allowed).

| gap | missnum_train | train3k | train_K5 |
|---|---|---|---|
| name + municipality (no gap; measured one step earlier, same other constants) | .9162 | .9861 | .9844 |
| 500 m | .9187 | .9872 | .9845 |
| **1000 m** | **.9236** | .9866 | .9845 |
| 2000 m | .9250 | .9866 | .9845 |

Chosen **1000 m** (2000 m risks merging distinct same-named streets and gains 0.0014 on one set).

### Things that were tested and dropped ("simple before complex")

| idea | result on train | decision |
|---|---|---|
| soft municipality boost (`place_boost_muni`) 0.1 / 0.3 | train3k .9866 -> .9871 / .9871; **train_stress .9848 -> .9839 / .9757** (the stress set appends wrong municipalities) | **dropped (0)**; the place hierarchy is still used to order same-named streets |
| settlement boost 0.1 | no change | dropped (0) |
| extrapolate beyond the last number by the street's own step (max 100 / 200 / 400 / 1000 m) | `missnum_train` .9220 / .9206 / .9184 / .9171 vs .9219 | dropped |
| exact-name street rule off (always trust the IR top-1 street) | `missnum_train` .9154 -> .8115 | **kept on**: it is the main fix for "Бул. Илинден 106 -> Булевар Асном 106" |
| street-level fallback "centroid" vs "none" | identical | kept (fallback chain requirement; rarely reached) |
| `near` field (POI names within R m as an IR field) | not built: the KG landmark query does the job (K5 .919 -> .989 on dev) | dropped |

### Place margin (settlement record vs same-named school)

A `place` record repeats its name in the `name` and `place` fields, so it beats a same-named school or shop
("ОУ Гоце Делчев, Аеродром" resolved to the village). If the IR top-1 is a place record and a non-place candidate
scores within `margin` of it, the non-place candidate is used.

| place margin | train3k | train_stress |
|---|---|---|
| 0 | .9903 | .9880 |
| 0.15 / 0.30 / 0.50 / 0.80 | .9904 | .9892 |

Chosen **0.30** (flat plateau). A query that is only a municipality or settlement name bypasses this and gets its
place record (`place_queries`).

## Final constants (`HybridConfig`)

```
max_streets 6          exact_name_streets True     street_margin 0.45     tie_eps 0.05     use_ties True
place_margin 0.30      place_queries True          place_boost_muni 0     place_boost_settlement 0
landmark_radius_m 150  landmark_candidates 5       landmark_policy medoid street_level centroid
kg.STREET_GAP_M 1000
```

## Remaining weaknesses (see `reports/p5_error_analysis.md`)

- A typo in the street name **and** a missing house number (K2 on `missnum`: .846): no exact-name street exists, the IR
  decides the street, and a wrong street costs a full point.
- K5 targets 90-150 m from the landmark that are not the medoid of the street objects near it.
- Chain/branch POIs with identical names (K6).
