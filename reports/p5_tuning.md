# P5 tuning (train only)

Hybrid = IR candidates + a knowledge graph queried with SPARQL (`src/geoloc/hybrid.py`, `src/geoloc/kg.py`).
Every constant below was chosen on **train-derived** data. Dev, stress, the templated handmade set and the dev
`missnum` slice were looked at only after the constants were fixed. Dev was also used to debug single failures
(never to pick a threshold), so it is no longer pristine; stress and `missnum` are reported next to it.

**Everything in this file is reproducible with one command**, `python -m scripts.tune_hybrid --prepare` followed
by `python -m scripts.tune_hybrid --sweep all` (about 45 minutes; `--sweep radius,margin` runs a subset). The tables
below are its output on the final code (commit `1b90480` plus the review fixes). **They differ from the tables of the
first version of this file**, which came from an ad-hoc harness at an earlier code state (before the IR-trust rule,
the tie chain, the SPARQL expected-loss choice and the street-level fallback): e.g. `train_K5` at 150 m was .9844
then and is .9876 now, and the 0.15 / 0.60 margin rows were measured one step earlier. No decision changed except
the landmark radius (below).

## Tuning sets (all from `data/queries/train*`; none touches dev targets)

| name | content | n |
|---|---|---|
| `train3k` | `random.Random(11).sample(train queries, 3000)` | 3,000 |
| `train_K5` | `random.Random(12).sample(train queries, 3000)` filtered to K5 | 508 |
| `train_stress` | `scripts.make_stress` on train (seed 20261217), then `random.Random(21).sample(., 2500)` | 2,500 |
| `missnum_train` | `scripts.make_missing_number` on train K1-K3 (target and exact duplicates removed from the gazetteer, seed 20261217) | 600 |

Grids are coarse on purpose and a value is taken from the middle of a flat region. Scores are mean `s`. All sweep
tables were run with the landmark radius still at 150 m (it was changed to 175 m afterwards, from the radius table
itself), so their `defaults` rows are the 150 m configuration; the last table ("Final defaults") is the final 175 m
configuration. The two differ by 0.0004 on `train3k`.

## Landmark radius (the choice that changed)

### Sweep: landmark radius (m), medoid vs nearest vs landmark point only

| setting | train_K5 |
|---|---|
| defaults | 0.9876 |
| 80 medoid | 0.9506 |
| 80 nearest | 0.9484 |
| 100 medoid | 0.9621 |
| 100 nearest | 0.9585 |
| 125 medoid | 0.9736 |
| 125 nearest | 0.9691 |
| 150 medoid | 0.9876 |
| 150 nearest | 0.9801 |
| 175 medoid | 0.9859 |
| 175 nearest | 0.9799 |
| 200 medoid | 0.9817 |
| 200 nearest | 0.9799 |
| 250 medoid | 0.9735 |
| 250 nearest | 0.9799 |
| 400 medoid | 0.9478 |
| 400 nearest | 0.9786 |
| landmark point only | 0.9384 |


The curve is sharp below 150 m and flat above it (medoid): .9506 (80), .9621 (100), .9736 (125), **.9876 (150)**,
.9859 (175), .9817 (200), .9735 (250), .9478 (400); landmark point only .9384. 150 m is the generator's own rule
(`Predlog.md` 3.2, landmark within 150 m of the target), so it is the train optimum by construction. The real test set
contains a hand-collected part whose distances follow no generator, and a radius slightly above the optimum loses
little where the optimum is sharp on the low side. The agreed rule was: if 175 m costs at most about 0.002 on
`train_K5`, take 175 m. It costs **0.0017** (.9876 -> .9859), so the default is **175 m**. On dev, whose generator
is the same 150 m rule, this costs 0.0006 overall (K5 .9889 -> .9851): the price of robustness, paid knowingly.
Medoid beats nearest at every radius up to 200 m.

## Sweep tables (final code, radius 150 m)

### Sweep: Street margin

| setting | train3k | train_stress | missnum_train |
|---|---|---|---|
| defaults | 0.9912 | 0.9899 | 0.9203 |
| 0.15 | 0.9856 | 0.9847 | 0.9211 |
| 0.3 | 0.9902 | 0.9879 | 0.9203 |
| 0.45 | 0.9912 | 0.9899 | 0.9203 |
| 0.6 | 0.9916 | 0.9899 | 0.9173 |

### Sweep: Near-tie epsilon (and ties off)

| setting | train3k | train_stress | missnum_train |
|---|---|---|---|
| defaults | 0.9912 | 0.9899 | 0.9203 |
| 0.02 | 0.9912 | 0.9899 | 0.9203 |
| 0.05 | 0.9912 | 0.9899 | 0.9203 |
| 0.1 | 0.9912 | 0.9899 | 0.9203 |
| ties off | 0.9911 | 0.9897 | 0.9192 |

### Sweep: Tie chain gap

| setting | train3k | train_stress | missnum_train |
|---|---|---|---|
| defaults | 0.9912 | 0.9899 | 0.9203 |
| 0.0 | 0.9909 | 0.9892 | 0.9220 |
| 0.01 | 0.9912 | 0.9900 | 0.9202 |
| 0.02 | 0.9912 | 0.9899 | 0.9203 |
| 0.04 | 0.9909 | 0.9892 | 0.9220 |

### Sweep: Street entity gap (m)

| setting | train3k | train_K5 | missnum_train |
|---|---|---|---|
| defaults | 0.9912 | 0.9876 | 0.9203 |
| 500 | 0.9915 | 0.9876 | 0.9153 |
| 1000 | 0.9912 | 0.9876 | 0.9203 |
| 2000 | 0.9912 | 0.9876 | 0.9217 |

### Sweep: Soft place boost (municipality / settlement)

| setting | train3k | train_stress | missnum_train |
|---|---|---|---|
| defaults | 0.9912 | 0.9899 | 0.9203 |
| muni 0.1 | 0.9918 | 0.9895 | 0.9203 |
| muni 0.3 | 0.9918 | 0.9815 | 0.9203 |
| settlement 0.1 | 0.9912 | 0.9899 | 0.9203 |

### Sweep: Place margin (settlement record vs same-named school)

| setting | train3k | train_stress |
|---|---|---|
| defaults | 0.9912 | 0.9899 |
| 0.0 | 0.9907 | 0.9887 |
| 0.15 | 0.9912 | 0.9899 |
| 0.3 | 0.9912 | 0.9899 |
| 0.5 | 0.9912 | 0.9899 |
| 0.8 | 0.9912 | 0.9899 |

### Sweep: Exact-name street rule

| setting | train3k | missnum_train |
|---|---|---|
| defaults | 0.9912 | 0.9203 |
| off | 0.9900 | 0.8200 |


## Other constants

Reading the tables: the default is the row equal to `defaults`.

- **Street margin 0.45**: higher margins gain a hair on `train3k` and lose on `missnum_train` (0.6: -0.003); 0.15
  loses 0.006 on `train3k`.
- **Tie epsilon 0.05** is only a cap now: the chain gap (0.02) always breaks first, so 0.02 / 0.05 / 0.1 are identical.
  Ties off costs 0.001. The chain gap exists because a street's 18 records at 0.96 must not outvote the two exact POIs
  at 1.0 ("Kaj Serdarot"); 0 and 0.04 are within 0.0007 on train and 0.02 keeps the 20-POI probe at 1.000.
- **Street entity = name + settlement + 1000 m gap** (deviation from the brief's "name + municipality": boulevards
  cross municipality borders). 500 m loses 0.005 on `missnum_train`, 2000 m gains 0.0014 and risks merging distinct
  streets that share a name. Measured at the first version of this file: name + municipality scored .9162 on
  `missnum_train` where name + settlement + 1000 m scored .9236.
- **Soft municipality boost stays 0**: 0.1 gains .0006 on `train3k` and loses .0004 on `train_stress` (the stress set
  appends wrong municipalities); 0.3 loses .0084 there. Settlement boost: no effect.
- **Place margin 0.30**: 0 loses .0005 / .0012, every value from 0.15 to 0.8 is identical.
- **Exact-name street rule stays on**: off, `missnum_train` falls from .9203 to .8200.


## Tested and dropped earlier ("simple before complex")

| idea | result on train | decision |
|---|---|---|
| extrapolate beyond the last number by the street's own step (100 / 200 / 400 / 1000 m) | `missnum_train` .9220 / .9206 / .9184 / .9171 vs .9219 | dropped (code removed) |
| `near` field (POI names within R m as an IR field) | not built: the KG landmark query does the job (K5 .919 -> .985 on dev) | dropped |
| municipality boost | see above | 0 |

## Final constants (`HybridConfig`, `kg.STREET_GAP_M`)

The sweeps below were run before the simplification pass that removed the never-varied switches (ablation toggles, place boost, landmark policy `nearest`/`landmark`, `street_level`); the shipped behaviour is the default of each one (medoid landmark policy, centroid street level, exact-name streets on, ties on, no place boost). `scripts.tune_hybrid` still sweeps the numeric constants.

```
max_streets 6          street_margin 0.45     tie_eps 0.05  tie_gap 0.02
place_margin 0.30      landmark_radius_m 175  landmark_candidates 5
kg.STREET_GAP_M 1000   hybrid.MAX_TIED 30 (systematic sample above it)
```

Final defaults on the four tuning sets (`python -m scripts.tune_hybrid --sweep defaults`):

| setting | train3k | train_K5 | train_stress | missnum_train |
|---|---|---|---|---|
| defaults | 0.9908 | 0.9859 | 0.9896 | 0.9203 |


## Remaining weaknesses

- A typo in the street name **and** a missing house number (K2 on `missnum`: .8475): no exact-name street exists, the IR
  decides the street, and a wrong street costs a full point.
- K5 targets 90-175 m from the landmark that are not the medoid of the street objects near it.
- Chain/branch POIs with identical names (K6).
