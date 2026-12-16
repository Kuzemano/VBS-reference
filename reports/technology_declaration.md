# Technology declaration (for the submission write-up)

Predlog §4.2 lists the technologies a solution may combine. This file states, for both submissions, which ones we
use, which code does what, and every grey area a jury might question. The detailed maps are in
`reports/p4_retrieval_design.md` (Pure IR) and `reports/p5_hybrid_design.md` (Hybrid, full technology table).

| Submission | Declared technologies | Not used |
|---|---|---|
| **Pure IR** (`--build-arg MODE=pure`) | Information retrieval only | knowledge graph, LLM, traditional ML, deep networks, GNN |
| **Hybrid** (default image) | Information retrieval + Knowledge graph (RDF graph of the gazetteer, SPARQL; rule-based parsing as in Predlog's KG row) | LLM, traditional ML (no trained model of any kind), deep networks, GNN |

No learned model is trained or shipped. No network is used at run time. Every prediction is a gazetteer object, an
interpolation between two gazetteer objects on the same street, or a documented fallback (street, municipality, city).

## Pure IR: what ranks

BM25F over fielded documents (name, street, alias, house number, place), fused linearly with a field-max character
n-gram (3–4) TF-IDF scorer. The top-1 record is the answer. Nothing else ranks.

Grey areas to declare:

| # | Grey area | Our reading |
|---|---|---|
| P1 | Score fusion `(1 − α)·bm/max + α·ng/max` of two IR scorers; α = 0.3 and the BM25F field weights tuned on train | fusion of two IR scores is IR |
| P2 | Index-time document expansion: street aliases propagated by a string-equality join on (normalised street, municipality); a fixed municipality exonym table; settlement `name:sq`; address names that only repeat street + number are cleared | building the IR index (documents), not ranking |
| P3 | Normalisation tables (homoglyph folding, Cyrillic↔Latin transliteration, abbreviations, digraphs), applied identically to documents and queries | the allowed fixed-table helper |
| P4 | Ties broken by gazetteer row order | deterministic, not a ranking signal |
| P5 | Fallback chain pure → frozen BM25 baseline → city centre (median of address and POI coordinates) | the baseline is also IR; the centre is a computed constant, not a ranking |
| P6 | Gazetteer loading (both submissions): `kind` labels are lower-cased and mapped through a fixed synonym table (e.g. `named_object` → `poi`, `highway` → `street`, `settlement` → `place`; unknown labels kept and warned); the organiser file is used unless it has fewer than 1,000 usable records, in which case our own extraction baked into the image is used (ERROR logged) | fixed-table I/O normalisation and input selection, not ranking |

## Hybrid: what ranks or selects

IR proposes candidates for the whole query, the street part and the landmark phrase. The knowledge graph resolves
them with SPARQL: the street entity, the exact house number, the two neighbouring numbers of the same parity for
interpolation, objects of the street within 175 m of a landmark (custom `geof:distance`), the place hierarchy, the
street / municipality / city fallbacks, and an expected-loss choice among near-tied candidates.

Grey areas to declare:

| # | Grey area | Our reading |
|---|---|---|
| H1 | The rule-based parser (`parse.py`: house number, `бб`, landmark phrase, place mentions) is counted as part of the KG technology | Predlog §4.2 lists "парсирање со правила" in the KG row |
| H2 | Five Python decision rules with train-tuned constants: street margin 0.45, place margin 0.30, landmark pair score (IR + IR + 1 for a KG exact-name flag), "whole query is one POI name" test, tie chain (eps 0.05, gap 0.02) | fusion rules over IR scores and KG flags; listed in `p5_hybrid_design.md` |
| H3 | IR score of a street entity = max IR score of its member records (`numpy.maximum.reduceat`); Python `max()` by IR score among same-number SPARQL results | aggregation of IR scores over KG-defined groups |
| H4 | Expected-loss choice: IR scores are written into the graph as transient `gz:candidate` triples and one SPARQL query maximises `Σ irScore · s(geof:distance)` using the official metric `s(d)`; at most 30 candidates (systematic sample above that), memoised | computed in SPARQL; uses coordinates, which pure mode never does |
| H5 | `geof:distance` is a custom Haversine function registered with rdflib, on point geometry only (not a full GeoSPARQL engine) | allowed distance helper |
| H6 | House-number interpolation arithmetic (`geo.resolve_number`); SPARQL chooses the two neighbours; the resulting point is not itself a gazetteer object | allowed arithmetic helper |
| H7 | KG construction: street entities are same-name records per settlement, split by single-linkage at a 1000 m gap (scipy `cKDTree`), done once at startup | graph construction (entity resolution), not query-time ranking |
| H8 | Fixed choices: landmark radius 175 m (train optimum 150 m, the generator's own rule; widened for robustness); `ул. N` read as `Улица N`; glued words like `Кордис1` not split when they are index terms | fixed parameters and fixed-table rewrites |
| H9 | The graph is our RDF projection of `gazetteer.jsonl` (point geometry). An organiser `gazetteer.ttl` is used only if it uses our vocabulary; a foreign-vocabulary file is ignored, with the reason logged | the organiser gazetteer is still the data source; only its RDF form is ours |
| H10 | Per-query and whole-run fallback hybrid → pure ranking | robustness, not a ranking signal |
| H11 | Dev is optimistic: dev failures were used for debugging (tuning is train-only), and there is no real hand-collected evaluation set (our handmade set is generated from templates) | disclosed limitation |

## Data and licence

The gazetteer is extracted from the frozen OSM extract `data/macedonia-261212.osm.pbf` (SHA-256 checked). At run time
the organisers' gazetteer is always used when present; our own extraction is baked into the image only as a backup
for a missing or near-empty organiser file. Map data © OpenStreetMap contributors, ODbL 1.0; the image carries a
`NOTICE` file.
