# P1 gazetteer extraction design (architect review, 2026-12-16)

Accepted by the main session. All figures were measured on `data/macedonia-261212.osm.pbf` (SHA-256 `6e1bcea4…`)
with pyosmium 4.4.0 + shapely 2.2.0.

## 1. Boundaries

All 11 relations exist and each one assembles into a single valid polygon. The 10 municipalities tile the city
exactly: the symmetric difference is 0 km² and there are no overlaps.

| Role | rel id | admin_level | canonical name | name:sq |
|---|---|---|---|---|
| City filter | **2439740** | 6 | Град Скопје | Qyteti i Shkupit |
| Municipality | 2432325 | 7 | Аеродром | – |
| Municipality | 2433475 | 7 | Бутел | Komuna e Butelit |
| Municipality | 2433366 | 7 | Гази Баба | Komuna e Gazi Babës |
| Municipality | 2440352 | 7 | Ѓорче Петров | – |
| Municipality | 2440380 | 7 | Карпош | – |
| Municipality | 2432321 | 7 | Кисела Вода | – |
| Municipality | 2440308 | 7 | Сарај | Komuna e Sarajit |
| Municipality | 2439777 | 7 | Центар | – |
| Municipality | 2433521 | 7 | Чаир | Komuna e Çairit |
| Municipality | 2433628 | 7 | Шуто Оризари | Komuna e Shutkës |

- The 11 ids are hardcoded. Canonical name = the `name` tag minus the "Општина " prefix. Assert the names at load time.
  **Never match by name**: rel 2605589 "Општина Центар Жупа" and rel 6867566 "Сарај" (a level-8 village near 22.7 E)
  are other places.
- The inside-city test is `covers` on rel 2439740, so boundary points count as inside.
- The city spans 21.15–21.59 E and 41.89–42.16 N, which is larger than the §3.5 bbox. Counts inside the city are
  therefore about 2.5% higher than the bbox counts, not lower.

## 2. Settlement

- `settlement` = the `name` of the containing **admin_level=8** relation. 54 of them lie inside the city and tile
  it exactly.
- The urban core is rel **6966465 "Скопје"** (place=city), so all of urban Skopje, urban Сарај included, gets
  "Скопје". The other 53 are villages and suburbs, e.g. Драчево 6966468.
- Rejected sources:
  - Level-9 relations: they carry the municipality names, so they add nothing.
  - `addr:city`: missing on 2,875 addresses and noisy. Agreement with the polygons is still over 98%.
  - Nearest place node.
- **Tie rule** for points on a shared border (64 points touch 2 municipalities, 4 touch 2 settlements): take the
  covering polygon with the **smallest relation id**.

## 3. Kinds and selection

Each OSM object yields at most one record. Precedence: **poi > address > street > place**.

- **poi**: has `name` and any of `amenity|shop|office|tourism|healthcare|public_transport`. Any OSM type.
  If it also has `addr:street` and `addr:housenumber`, keep them in `street` and `housenumber`. In P2, any record
  with a street and a number can be a K1–K3 target, whatever its kind.
- **address**: has `addr:street` + `addr:housenumber`. Nodes (entrances included), ways and multipolygon relations.
  - Drop objects with a housenumber but no `addr:street` (441). Report the count; never guess a street.
  - `addr:interpolation`: 0 inside the city, so ignored.
  - `names.name` = the object's own `name`, otherwise `"{street} {housenumber}"` (as in the §3.1 example).
- **street**: ways and relations with `highway` + `name`, where highway ∉ {proposed, abandoned, razed, disused,
  platform, bus_stop}.
  - Nodes never become streets.
  - Merge into **one record per (folded name, municipality, settlement)**. Municipality and settlement are assigned per way
    from the way's own centroid.
  - `osm_id` = `way/<smallest way id in group>`. A relation-only group uses `relation/<smallest id>`.
  - Store the sorted member list in `members`.
  - `names.*` = the most common non-null value per key; ties go to the lexicographically smallest value.
  - Spread check: max node-to-centroid distance has median 162 m, p90 589 m, p99 1.66 km.
- **place**: named `place=*` nodes, ways and relations inside the city, plus the 10 municipality relations.
  Do not emit the city relation or the level-8/9 relations as records.

## 4. Coordinates

- Node: its location.
- Way: the mean of its **unique** node ids, so a closed way's repeated node is counted once.
- Multipolygon relation: the mean of the unique node ids over its `outer` member ways.
- Merged street: the mean of the unique node ids across all its ways.
- Municipality record: the location of its `admin_centre` member node if present (9 of 10), otherwise the polygon
  centroid (Карпош).
- The inside-city test and the settlement/municipality assignment all use this point.

## 5. Schema

Exactly as in §3.1, plus `tags` (raw tags, keys sorted, values untouched) and `members` (street records only;
the key is omitted elsewhere).

- `osm_id` is `node/N`, `way/N` or `relation/N`.
- `housenumber` is the raw string after strip.
- `municipality` is the canonical name from the table.
- **Homoglyph folding applies to derived fields only**: `names.*` except `name:sq`, `street`, `settlement`.
  Raw values stay in `tags`.
- Folding rule, per whitespace token: if the token contains at least one Cyrillic letter and all of its Latin
  letters are in `A a B C c E e H J j K k M O o P p T X x Y y S s`, map them to
  `А а В С с Е е Н Ј ј К к М О о Р р Т Х х У у Ѕ ѕ`.
  Examples: "Cкoпje"→"Скопје", "Францe"→"Франце", "Sид"→"Ѕид", "Shkup" unchanged.
- **The runtime must not depend on `tags` or `members`**: the official gazetteer will not have them.

## 6. Determinism

- Sort by (osm type node=0, way=1, relation=2; numeric id).
- Round lat/lon to 6 decimals.
- Write with `ensure_ascii=False`, schema key order, UTF-8 and `newline="\n"`.
- Iterate sorted wherever a dict or set feeds the output.
- No timestamps in the report. The report prints the PBF SHA-256 and "© OpenStreetMap contributors, ODbL 1.0".

## 7. Expected counts (gate targets, inside rel 2439740)

| Metric | §3.5 bbox | Architect bbox | **Inside city** |
|---|---|---|---|
| objects with addr:housenumber | 9,289 | 9,296 | 9,527 |
| … with addr:street | 8,849 | 8,856 | 9,086 |
| POI objects | 3,528 | 3,808 | 3,867 |
| distinct named highway-way names | 1,497 | 1,496 | ~1,500 |
| street names with old_name | 40 | 40 | 40 |
| street names with name:sq | 22 | 22 | 23 |

- The POI difference comes from `tourism`: excluding it gives 3,541 in the bbox, so §3.5 probably left it out.
  We follow the §3.1 table.
- Final records: **address 8,199 · poi 3,867 (887 also have street + number) · street 1,729 · place 273 ·
  total 14,068**. (The design measured 1,730 streets; the P1 review found one street split by a homoglyph
  variant, "Францe" with a Latin e, so grouping now uses the folded name.)
- Duplicates: 693 (street, number) keys occur more than once; in 94 of them the copies are more than 200 m apart.
  These are reported, and the P2 ambiguity filter handles them.

## 8. Risks carried forward

- The official gazetteer may differ (per-way streets, two records per address+POI object, no `tags`).
  Runtime indexing must use schema fields only and tolerate duplicates.
- Сарај (44 addresses) and Шуто Оризари (76) are tiny. P2 should hold out a mid-size municipality (Чаир, Аеродром
  or Гази Баба) for the dev "unseen" slice.
- 5 municipalities have no `name:sq`. The K7 alias table needs hand-written forms: Aerodrom, Gjorçe Petrov, Karposh,
  Kisella Vodë, Qendër.
