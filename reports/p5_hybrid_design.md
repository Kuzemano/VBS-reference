# P5 hybrid design: IR + knowledge graph

`--mode hybrid` = **IR** (the Pure-IR retriever, unchanged) **+ KG** (the gazetteer as an rdflib graph, queried with
SPARQL), plus the rule-based parser that `Predlog.md` 4.2 lists inside the KG row ("парсирање со правила").
`--mode pure` and `--mode baseline` are untouched: the container output for dev v2 is byte-identical
(pure sha256 `7227c30e...`, baseline `cb66ba48...`), and `--mode pure` does not import rdflib
(`tests/test_hybrid.py::test_pure_mode_does_not_load_the_knowledge_graph`).

## Technology map (what ranks or selects stays inside IR or KG)

| pipeline step | technology | code | note |
|---|---|---|---|
| read queries and gazetteer, write predictions | allowed helper (I/O) | `predict.py`, `io.py` | |
| script folding, transliteration, abbreviation and digraph tables | allowed helper (fixed table) | `normalize.py` | same function for graph literals and queries |
| split a query into house number, `бб`, landmark phrase, place mentions, postcode, street text | rule-based parsing, part of the KG technology row | `parse.py` | regular expressions and fixed tables only |
| candidates for the whole query, the street part and the landmark phrase | **IR** | `retrieval/pure.py` (BM25F + field-max char n-gram) | every score used downstream is an IR score |
| street entity of each IR candidate, "street name equals the query's street name" | **KG** | `kg.py` (`gz:onStreet`, `gz:streetKey`, `gz:streetAlias`) | index read back from the graph with SPARQL at startup |
| exact house number on a street; same number with another suffix | **KG** | SPARQL `q_exact`, `q_samenum`, `q_exact_key` | prepared queries, `initBindings` |
| nearest lower / higher number of the same parity | **KG** | SPARQL `q_lower`, `q_higher` (`ORDER BY DESC(?p = ?tp) DESC(?num) LIMIT 1`) | `gz:houseParity` is a graph literal |
| interpolation arithmetic between the two returned points | allowed helper (distance / arithmetic) | `geo.resolve_number` | the choice of the two points is the SPARQL query |
| objects of the street within R of the landmark | **KG** (GeoSPARQL style) | SPARQL `q_near` with the registered `geof:distance` | `FILTER(geof:distance(?w,?lw) <= ?radius) ORDER BY ?d` |
| `geof:distance` itself | allowed helper (distance computation) | `kg.geof_distance` (Haversine), registered with `register_custom_function` | |
| landmark unique in its settlement | **KG** | SPARQL `q_same_name` (COUNT) | tie-break between equally scored IR landmark candidates |
| place hierarchy (municipality, settlement) | **KG** | `gz:inMunicipality`, `gz:inSettlement` | order of same-named streets is a SPARQL `ORDER BY` (`q_rank_streets`: place mentions matched with `EXISTS`, then IR score, then URI); a soft boost over IR scores was tried, set to 0 (it hurt the stress set) and removed in the simplification pass |
| street / municipality / city fallback | **KG** (aggregates) | SPARQL `AVG`, `ORDER BY geof:distance` (`q_street_avg`, `q_street_nearest`, `q_muni_avg`, `q_city_avg`) | street point nearest to the centroid of the street's records |
| expected-loss choice among near-tied IR candidates and among the objects near a landmark | **KG** (SPARQL) | `kg.expected_loss_choice`, `q_medoid` | the candidates and their IR scores are written to the graph as a transient `gz:candidate` set (removed after the query); one query computes `SUM(irScore_b * s(geof:distance(a, b)))` with the official `s(d)` and `ORDER BY DESC(...) ?a LIMIT 1` (ties: smaller URI; the sum is rounded to 1e-6 so float summation order cannot matter). No Python medoid remains. At most 30 candidates (systematic sample above that); results are memoised |
| street entity of the IR top-1 record and its score | IR + KG link | `hybrid._street_scores` | IR score of a street = best IR score of the records the KG links to it (`numpy.maximum.reduceat` over the KG's member lists) |
| output contract, fallback to pure, then baseline, then centre | allowed helper | `predict.py` | |

No classifier, learned model or hand-written candidate search is used. Python only prepares IR inputs, groups IR
scores by the KG's street entities and applies the decision rules below; it never scans the gazetteer for
geometry, never computes a medoid and never orders streets itself.

### Declared grey area: IR-score fusion rules with a KG flag

These five rules compare IR scores (or an IR index field) with a threshold or add a KG flag. They are the only
selection logic that is not a SPARQL query; each constant is tuned on train (`reports/p5_tuning.md`).

| rule | what it compares | constant |
|---|---|---|
| street margin | the street of the IR top-1 record is accepted when its street-only IR score is at least `(1 - m)` times the best street entity's score | `street_margin` 0.45 |
| place margin | when the IR top-1 is a `place` record, a non-place candidate whose IR score is within `m` of it wins | `place_margin` 0.30 |
| landmark pair score | landmark candidate and street candidate pairs are tried in the order of IR landmark score + IR street score + 1 if the street's name equals the query's street name (a KG flag); the first pair for which SPARQL finds street objects within the radius wins | radius 175 m |
| whole query is one POI name | a query with no `бб` and no street-type word is not a landmark query when nothing precedes the preposition ("Кај Џино"), when the IR top-1 record's own name contains a landmark preposition (a flag computed from the name at index time: "ресторан Кај Злате", a typo in "Жичница до Милениумски крст - Водно" and "Кај Перо, Орце Николов" all have the POI as IR top-1), or when its `name` field covers every query word | none |
| tie set | the near-tied set is the chain of IR scores within `tie_eps` of the top that breaks at the first drop larger than `tie_gap` | 0.05 / 0.02 |

Three more places where Python selects or builds structure, declared here so that nothing is hidden:

| place | what it does | why it is acceptable |
|---|---|---|
| `max()` by IR score among same-number SPARQL results (`hybrid._place_number`, `_exact_on_streets`) | when SPARQL returns several objects with the same house number on a street (a building way and its address node), the one with the highest IR score is taken | the candidates come from SPARQL and the ranking key is the IR score; no geometry is involved |
| single-linkage split of same-named streets at 1000 m (`kg._components`, scipy `cKDTree`) | builds the `gz:Street` entities when the graph is created: records with the same normalised name and settlement that lie within 1000 m of each other form one street | graph construction (entity resolution by name equality plus a distance threshold), done once before any query; the constant is tuned on train |
| the KG is built from our own jsonl projection | the graph has point geometry only (`POINT(lon lat)`, as in the gazetteer record); street ways are one point each | the organisers' `gazetteer.ttl` is loaded only when it uses this vocabulary (`gz:` namespace declared in its head and nearly every record found by `gz:osmId`); a foreign-vocabulary file is ignored, with the reason logged, and the graph is built from `gazetteer.jsonl` instead |

Two more readings are fixed-table rewrites, not rankings: `ул. 10` / `ul.10` is read as `Улица 10` (a village
street named by its number) before it is read literally as a street called "10"; the glued word `Кордис1` is not
split when it is itself an index term.

## The graph

Built once at startup from `gazetteer.jsonl` (schema fields only; never `tags` or `members`), 194,848 triples for the
14,068 records, or loaded from `<input>/gazetteer/gazetteer.ttl` when that file exists, parses in under
`MAX_TTL_BYTES` (64 MB) and uses this vocabulary for at least 99% of the records (checked with SPARQL; otherwise the
reason is logged and the jsonl build is used; nothing in a foreign vocabulary is guessed). We do not have the
organisers' `.ttl`; the round trip `build_graph -> turtle -> GazetteerKG.build` is tested.

```
gz:  https://r1.example.org/gazetteer#          geo: GeoSPARQL          geof:distance (custom function)

classes   gz:Municipality gz:Settlement gz:Street gz:StreetSegment gz:Address gz:POI gz:Place
links     object gz:inMunicipality M      object gz:inSettlement S
          address|POI gz:onStreet gz:Street       gz:StreetSegment gz:segmentOf gz:Street
          gz:Street gz:inMunicipality M (one or more) ; gz:inSettlement S
literals  gz:osmId gz:name gz:nameNorm gz:aliasNorm gz:streetKey gz:streetAlias gz:hasHouseNumber
          gz:houseNum (xsd:integer) gz:houseSuffix gz:houseParity (0/1) gz:lat gz:lon (xsd:double)
geometry  object geo:hasGeometry G ; G geo:asWKT "POINT(lon lat)"^^geo:wktLiteral
```

Deviation from the brief, measured on train (`reports/p5_tuning.md`): a `gz:Street` entity is one normalised street
name inside one **settlement**, split where two stretches of the name lie more than 1000 m apart, not one entity per
(name, municipality). Boulevards cross municipality borders and the neighbour numbers needed for interpolation sit in
the other municipality's entity (`missnum_train` .9162 -> .9236). The municipalities of the members are attached to
the entity. Street way records are `gz:StreetSegment` linked by `gz:segmentOf` (518 addresses have a street name without
any way record, hence the entity layer). Aliases (`old_name`, `name:sq`, ...) come from the street segments and from
any other record named like the street (any `kind` label), joined by normalised name, same settlement, within the gap.

## Performance (rdflib 7.6.0, after the review fixes)

| | |
|---|---|
| graph build (14,068 records, 194,848 triples) | 3.5 s (build) + 2.1 s (SPARQL materialisation of row/street indexes) |
| peak memory, 3,000 queries in the container | 568 MB |
| dev 1,500 queries, whole run | 29.2 s locally (13.7 ms/query incl. SPARQL; was 16.2 s before the expected-loss choice moved into SPARQL) |
| 3,000 queries in the container (`--cpus 4`) | 41 s |
| 3x gazetteer (42,204 records, 565,696 triples), 2,000 queries | 102 s (was 55 s before the fixes; the SPARQL expected-loss choice grows with duplicated records) |

SPARQL is the bulk of the resolution time. The expected-loss choice is the expensive query (it joins the candidate
set with itself: about 0.25 ms per pair, so 2.6 ms for 3 candidates, 97 ms for 20, 0.38 s for 40). That is why at most
`MAX_TIED` = 30 candidates go into one query (a systematic sample above it) and why identical candidate sets are
memoised. Only K5-style queries (landmark pools of 10-30 objects) and a few street-level ties need it. `q_exact_key`
averages 4 ms, `q_near` 8 ms, the neighbour queries about 1 ms. Prepared queries with `initBindings` are used
throughout; the candidate sets are transient triples (`gz:candidate` nodes) added and removed around each query.
Nothing was replaced by Python loops.

Two things worth recording. rdflib's join order matters: a two-pattern join on a bound literal plus a bound
settlement took 140 ms until the selective pattern was forced first with a sub-select (0.17 ms); `q_same_name` does
that. And rdflib iterates terms in hash order, so `SUM` over doubles could differ in the last bit between
`PYTHONHASHSEED` values; the expected-loss sum is therefore rounded to 1e-6 before it is ordered and ties go to the
smaller URI (`tests/test_hybrid.py::test_hybrid_output_is_identical_across_processes_and_hash_seeds`).

## Parser coverage (`tests/test_parse.py`)

House numbers `15`, `15а`, `15 а`, `15-а`, `15/2`, `бр. 15`, `бр15`, `број 15`, `nr. 5`, `No 5`, `#5`,
`Илинденска15`, `ул.Илинденска15`; numbers that belong to a street name (`11 Октомври`, `13 Ноември`, `50-та`) or to
a unit (`lok. 3`), phone numbers and `10xx` postcodes are not house numbers; `бб`, `б.б.`, `б/б`, `bb`, `без број`;
landmark prepositions до, кај, спроти, зад, покрај, крај, наспроти, близу, во близина на, pranë, afër, përballë,
prapa (not inside quotes, phrase to the next comma); municipalities in Cyrillic, Latin and Albanian spellings;
settlements from the gazetteer.
