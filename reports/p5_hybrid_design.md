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
| place hierarchy (municipality, settlement) | **KG** | `gz:inMunicipality`, `gz:inSettlement` read back by SPARQL | orders same-named streets; the soft boost is implemented and set to 0 (hurts the stress set) |
| street / municipality / city fallback | **KG** (aggregates) | SPARQL `AVG`, `ORDER BY geof:distance` (`q_street_avg`, `q_street_nearest`, `q_muni_avg`, `q_city_avg`) | street point nearest to the centroid of the street's records |
| medoid of a KG-selected or IR near-tied set | allowed helper (expected-loss arithmetic over the official `s(d)`) | `hybrid._medoid` | chooses among candidates the IR/KG already produced; adds none |
| choice between "IR top-1 street" and "best street-only match" | IR scores compared with a margin | `hybrid._address` | the margin (0.45) is tuned on train |
| output contract, fallback to pure, then baseline, then centre | allowed helper | `predict.py` | |

No classifier, learned model or hand-written candidate search is used. Python loops only prepare IR inputs, group
IR scores by the KG's street entities (`numpy.maximum.reduceat`), and compute the medoid; they never scan the
gazetteer for geometry.

## The graph

Built once at startup from `gazetteer.jsonl` (schema fields only; never `tags` or `members`), 194,848 triples for the
14,068 records, or loaded from `<input>/gazetteer/gazetteer.ttl` when that file exists, parses in under
`MAX_TTL_BYTES` (256 MB) and uses this vocabulary for at least 99% of the records (checked with SPARQL; otherwise the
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

## Performance (rdflib 7.6.0)

| | |
|---|---|
| graph build (14,068 records, 194,848 triples) | 3.5 s (build) + 2.1 s (SPARQL materialisation of row/street indexes) |
| peak memory, 3,000 queries in the container | 567 MB |
| dev 1,500 queries, per-query time incl. SPARQL | 6.1 ms (total run 16.2 s with a 5.8 s hybrid index) |
| 3,000 queries in the container (`--cpus 4`) | 25.7 s |
| 3x gazetteer (42,204 records, 565,696 triples), 2,000 queries | 55 s (index 18 s + 17 ms/query) |

SPARQL is about 75% of the resolution time on dev (6.3 s of 8.4 s over 1,224 queries): `q_exact_key` 4.3 ms mean,
`q_near` 8.3 ms mean, the neighbour queries about 1 ms. Prepared queries with `initBindings` are used throughout.
One finding worth recording: rdflib's join order matters. A two-pattern join on a bound literal plus a bound settlement
took 140 ms until the selective pattern was forced first with a sub-select (0.17 ms); `q_same_name` does that.
Nothing was replaced by Python loops.

## Parser coverage (`tests/test_parse.py`)

House numbers `15`, `15а`, `15 а`, `15-а`, `15/2`, `бр. 15`, `бр15`, `број 15`, `nr. 5`, `No 5`, `#5`,
`Илинденска15`, `ул.Илинденска15`; numbers that belong to a street name (`11 Октомври`, `13 Ноември`, `50-та`) or to
a unit (`lok. 3`), phone numbers and `10xx` postcodes are not house numbers; `бб`, `б.б.`, `б/б`, `bb`, `без број`;
landmark prepositions до, кај, спроти, зад, покрај, крај, наспроти, близу, во близина на, pranë, afër, përballë,
prapa (not inside quotes, phrase to the next comma); municipalities in Cyrillic, Latin and Albanian spellings;
settlements from the gazetteer.
