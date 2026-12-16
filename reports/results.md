# Results: baseline vs Pure IR vs Hybrid (IR + Knowledge Graph)

Measured on 2026-12-16 at commit `23e6536` (scores re-checked after the P7 hardening at `99060fa`: unchanged) with the official metric (`geoloc.evaluate`): `s = 1` for `d ≤ 50 m`,
linear down to `0` at `1000 m`, mean over all ids. All three systems use the same gazetteer
(`data/processed/gazetteer.jsonl`, 14,068 records, sha256 `59713b90…`). Scores, accuracies and recall come from
`python -m geoloc.predict --mode <mode>` then `python -m scripts.evaluate --group slice`; the confidence intervals
from `scripts/bootstrap_compare.py`, the probe rows from `scripts/p5_probes.py`, and the runtimes from container runs
(they vary by a few seconds between runs).

| System | What ranks | Docker |
|---|---|---|
| **baseline** | BM25 over one text field (Predlog §4.1 reference) | `--mode baseline` |
| **pure** | IR only: BM25F (fielded) fused with char n-gram TF-IDF | `--mode pure` (Pure-IR submission) |
| **hybrid** | IR candidates, then knowledge graph (rdflib RDF graph of the gazetteer, SPARQL) | default (Hybrid submission) |

## 1. Dev set (1,500 queries, synthetic, generator spec Predlog §3.2)

| | n | baseline | pure | **hybrid** |
|---|---|---|---|---|
| **overall** | 1500 | 0.9354 | 0.9786 | **0.9926** |
| K1 full address | 280 | 0.9796 | 0.9970 | 0.9970 |
| K2 typos / abbreviations | 343 | 0.8856 | 0.9785 | 0.9861 |
| K3 Latin script | 344 | 0.9900 | 0.9961 | 0.9990 |
| K4 old street name | 34 | 0.7789 | 0.9258 | 0.9823 |
| K5 `бб` + landmark | 234 | 0.8691 | 0.9186 | 0.9851 |
| K6 POI + place | 234 | 0.9828 | 0.9957 | 0.9957 |
| K7 Albanian | 31 | 0.7941 | 0.9997 | 0.9997 |
| held-out municipality (Гази Баба) | 350 | 0.9124 | 0.9811 | 0.9920 |
| seen municipalities | 1150 | 0.9424 | 0.9778 | 0.9928 |

Accuracy and distance (overall):

| | baseline | pure | hybrid |
|---|---|---|---|
| Acc@50 | 0.789 | 0.849 | 0.915 |
| Acc@100 | 0.846 | 0.905 | 0.972 |
| Acc@500 | 0.946 | 0.987 | 0.996 |
| median d (m) | 0.0 | 0.0 | 0.0 |
| K5 median d (m) | 103.1 | 100.5 | 40.4 |
| candidate recall@1 / @10 / @50 | .789 / .915 / .985 | .849 / .964 / .990 | .915 / .983 / .997 (¹) |

(¹) Hybrid's candidate list starts with its own resolved point, so its recall@1 equals its Acc@50 by construction.

Paired bootstrap, hybrid − pure (1,000 resamples, `scripts/bootstrap_compare.py`): overall +0.0141, 95% CI
[+0.0096, +0.0186]; K5 +0.0665 [+0.0471, +0.0895]; held-out +0.0109 [+0.0040, +0.0206]. Pure − baseline: +0.0432,
CI [+0.0325, +0.0543].

## 2. Robustness sets

| Set | n | baseline | pure | **hybrid** | What it tests |
|---|---|---|---|---|---|
| stress | 1500 | 0.9192 | 0.9719 | **0.9888** | dev targets with extra noise (wrong/extra place, case, spacing, more typos) |
| stress, held-out | 350 | 0.9000 | 0.9697 | 0.9856 | |
| missing house number | 300 | 0.6428 | 0.6887 | **0.9106** | number absent from the gazetteer (target and duplicates removed) |
| missing number, K1 / K2 / K3 | 82 / 116 / 102 | .660 / .576 / .705 | .709 / .629 / .741 | .954 / .848 / .948 | |
| missing number, held-out | 65 | 0.7876 | 0.7456 | 0.9504 | |
| missing number, median d (m) | | 217 | 209 | 25 | |
| handmade-style | 40 | 0.9719 | 0.9993 | 0.9993 | institution addresses from templates (**not** real collected addresses) |

Hybrid probe sets (`python -m scripts.p5_probes`):

| Probe | n | pure | hybrid |
|---|---|---|---|
| POI names containing до/кај (e.g. "Кај Џино") | 40 | 1.000 | 1.000 |
| same, with category word / case / Latin / typo variants | 167 | 0.940 | 0.954 |
| a house number on a street with no numbered records | 120 | 0.963 | 0.980 |

## 3. Runtime (container, `--network none --cpus 4 --memory 16g`)

| | baseline | pure | hybrid |
|---|---|---|---|
| 1,500 dev queries, total | ~2 s | ~3 s | ~30 s |
| per query | 0.16 ms | 0.6 ms | 13–14 ms |
| 3,000 queries | | | 39–44 s wall, peak RSS 524–567 MB |
| 3× gazetteer (42k records), 2,000 queries | | | ~101 s wall, peak RSS 1.35 GB |

The limit is 1 h for about 2,000 queries. Image size 478 MB (includes the backup gazetteer).

Output sha256 prefixes on dev: hybrid `d3e078aa` (since P7: output coordinates rounded to 7 decimals), pure `7227c30e`,
baseline `cb66ba48`.

## 4. How to read these numbers

- **Dev is synthetic and optimistic.** Queries come from our own generator, built to the Predlog §3.2 spec from the
  same gazetteer. Individual dev failures were used for debugging (no threshold was tuned on dev; tuning is train-only,
  `scripts/tune_pure.py`, `scripts/tune_hybrid.py`).
- **Stress is not independent of dev**: it reuses the dev targets with different noise.
- **The handmade set is not real data.** It is generated from templates. The organisers' hand-collected real subset
  (~150 queries) is the main unmeasured risk. Real addresses have forms our generator does not produce (missing house
  numbers, POI names with prepositions, extra category words), which is why the missing-number set and the probes
  exist.
- **The held-out municipality** (Гази Баба, never seen in training queries) scores on par with the seen ones for pure
  and hybrid, so there is no sign of fitting to seen municipalities.
- The K5 landmark radius was set to 175 m although the train optimum is 150 m (the generator's own rule), to avoid
  fitting the generator; this costs 0.0006 on dev.

## 5. Ladder: where the gains come from

| Step | dev | missing number | Commit |
|---|---|---|---|
| baseline BM25 (Predlog §4.1) | 0.9354 | 0.6428 | df22032 |
| + normalisation, fielded BM25F, char n-grams (Pure IR) | 0.9786 | 0.6887 | 57dcdfc |
| + KG street and house-number resolution (interpolation) | 0.9799 | 0.9050 | 1b90480 (ladder A) |
| + KG landmark route (K5) | 0.9914 | 0.9050 | 1b90480 (ladder B) |
| + tie handling, place margin (expected-loss choice in SPARQL) | 0.9926 | 0.9106 | 8c0fa7c / 4d4cad3 |

Details: `experiments/EXPERIMENTS.md` (append-only log), `reports/p4_retrieval_design.md`, `reports/p5_hybrid_design.md`
(technology map and declared grey areas), `reports/p5_tuning.md`, `reports/p5_error_analysis.md`.

Map data © OpenStreetMap contributors, ODbL 1.0.

## Real addresses (added 2026-12-16)

50 addresses copied verbatim from Skopje organisations' own web pages (`data/real/`, method and sources in
`data/real/COLLECTION_LOG.md`); truth = the organisation's OSM object, matched by name and checked against
the published address. Scored once, with no tuning on it.

| mode | score | Acc@50 | Acc@100 | Acc@500 | median d (m) |
|---|---|---|---|---|---|
| baseline | 0.7595 | 0.380 | 0.520 | 0.820 | 90.3 |
| pure | 0.8880 | 0.780 | 0.840 | 0.880 | 10.1 |
| hybrid | **0.9184** | 0.800 | 0.880 | 0.920 | 8.2 |

Real data costs about 0.07 against dev (hybrid 0.9926). Misses (hybrid): 2 queries ending in
"Република Северна Македонија" matched the government building ("Влада на Република Северна Македонија")
instead of the address (both are exact when the country words are removed); 1 English address with a street
spelling that differs from OSM (Kjurchiska); 1 village "Str.1 nn" address (Canyon Matka, 2 km); 1 hotel
whose OSM node is 123 m from the address point; 3 `бб`/near misses with partial credit (89–347 m).
Caveat: every row is an organisation mapped in OSM, so unmapped addresses are not measured.
