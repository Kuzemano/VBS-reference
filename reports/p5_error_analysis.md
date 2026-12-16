# P5 error analysis: the 50 worst dev queries, Pure IR before and Hybrid (IR + KG) after

> Numbers in this file are from commit 1b90480 (hybrid 0.9932). After the M3 review fixes (landmark radius 175 m,
> SPARQL expected-loss choice, POI-name guard, street-level fallback) hybrid is 0.9926 on dev; see `experiments/EXPERIMENTS.md`.

Dev v2, 1,500 queries. Pure 0.9786 (32.1 points lost over the whole set), hybrid 0.9932 (10.2 points lost).
Source: `--mode pure` and `--mode hybrid` predictions of the same container build (`out_*_dev/predictions.jsonl`),
ranked by score, ties by id. Categories are assigned by rule from the key (target record, edits) and the predicted
record: the landmark itself, the same street name as the target, the number, the K type. They describe what the
prediction is, not why the retriever chose it.

## Reading the two lists

**Before (pure).** The 50 worst queries hold 22.9 of the 32.1 lost points.
- **K5 is the largest block** (29 of the 50). Pure returns the landmark itself (`returned the landmark itself`) or an
  arbitrary record of the street near it (`wrong object on the right street`); with a typical 100-150 m between the
  landmark and the target each costs 0.1-0.15, and a wrong landmark or street costs the full point (4 queries, 3.3 points).
- **K2 typos in the street name** (8 queries, 6.2 points): the street-only evidence is too weak and an exact-number
  record on a look-alike street wins.
- **K4**: the old name resolves to a same-named street elsewhere or a neighbour.
- Right street, wrong number or duplicate object: small losses.

**After (hybrid).** The 50 worst hold 9.0 of the 10.2 lost points, and 35 of them lose less than 0.1 each.
- **K5 now loses 2.7 points in total (pure 19.1), 1.8 of them in this list, mostly 0.05-0.1 per query**: the SPARQL query finds the objects of the street within
  150 m of the landmark and the medoid is returned; the target is simply another object of that set.
  Pure loses 10.4 points on K5 in its own list. The hybrid K5 is 0.9885 (pure 0.9186, paired CI of the difference
  [+0.051, +0.093]); Acc@500 for K5 is 1.000.
- **The full zeros are four K2 typo queries and one K6 chain-POI query** (K2 typo rows 2.55 + 2.00 points, K6 1.00). In those the street name
  is not in the gazetteer under any spelling close to the query (`Трдор Алекс.`, `Вале`, `Улиа 5`), so neither IR nor the
  KG has a street to anchor the number on. That is the ceiling of the rule-based parser plus character n-grams, and the
  one place where a learned reranker (P6) could still add something; the recall@10 for K2 is 0.997, so the candidate is
  there.
- **K4** (4 queries, 0.5 points): old names that equal a current street in another place; the 1000 m street entity and
  the place order resolve most of them.
- No query got worse by more than 0.08, and all of those are K5 cases where pure happened to land on the landmark that was very
  close to the target (e.g. `ул. Бледски Договор бб, кај Паркинг ГОБ`: pure 0 m, hybrid 111 m); across the dev set
  156 queries improve by more than 0.02 (+22.5 points) and 14 get worse (-0.6 points).

# Before: Pure IR

## Pure: the 50 worst dev queries (total loss over all 1500 queries = 32.1 points; these 50 = 22.9)

| category | queries | points lost |
|---|---|---|
| K5: wrong object on the right street | 14 | 5.93 |
| K5: returned the landmark itself (target 20-150 m away) | 11 | 1.12 |
| K2: wrong street (typo or look-alike street name) | 8 | 6.15 |
| K5: wrong street or wrong landmark | 4 | 3.33 |
| K4: old/Albanian name resolves to another street or a same-named one elsewhere | 4 | 2.39 |
| K1: right street, wrong number or duplicate | 3 | 0.37 |
| K2: right street, wrong number or duplicate | 2 | 1.13 |
| K3: wrong street (typo or look-alike street name) | 1 | 1.00 |
| K6: other POI with a similar or identical name (chain / branch) | 1 | 1.00 |
| K3: right street, wrong number or duplicate | 1 | 0.23 |
| K1: wrong street (typo or look-alike street name) | 1 | 0.21 |

| id | K | query | d (m) | s | category |
|---|---|---|---|---|---|
| dv000176 | K5 | ул. Вера Јоциќ бб, зад Grigos Market | 2888 | 0.00 | K5: wrong street or wrong landmark |
| dv000181 | K5 | Божидар Аџија бб, до Симпл., Скопје | 2296 | 0.00 | K5: wrong object on the right street |
| dv000280 | K3 | Ulica 10 br. 9, Skopje, Gorce Petrov | 3114 | 0.00 | K3: wrong street (typo or look-alike street name) |
| dv000455 | K2 | Булевар Ѓорче Петров бр 1 | 1464 | 0.00 | K2: right street, wrong number or duplicate |
| dv000541 | K5 | Булевар Илинден бб, до Хотел Скопје, Скопје | 3847 | 0.00 | K5: wrong street or wrong landmark |
| dv000604 | K5 | ул. Георги Димитров бб, спроти Фарина, Скопје | 4175 | 0.00 | K5: wrong street or wrong landmark |
| dv000772 | K5 | ул. Методија Андонов Ченто бб, кај Б Петрол, Скопје | 1571 | 0.00 | K5: wrong object on the right street |
| dv000919 | K2 | ул. Трдор Алекс. бр. 62, Скопје | 7476 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001000 | K2 | ул. Вале бр. 24 | 2638 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001035 | K6 | ДИМ 21 Маркет, Скопје | 8458 | 0.00 | K6: other POI with a similar or identical name (chain / branch) |
| dv001184 | K2 | Његшоева бр. 1 Карпош | 1990 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001185 | K4 | Булевар Едвард Кардељ, Гази Баба | 1343 | 0.00 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv001380 | K2 | ул. Ваандовска бр. 2, Скопје, Гази Баба | 4795 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001496 | K2 | Улиа 5 бр. 7, Скопје, Ѓорче Петров | 2196 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001304 | K5 | ул. Ќемал Сејфула бб, спроти Веро Маркет, Скопје | 848 | 0.16 | K5: wrong object on the right street |
| dv000288 | K4 | ул. Иво Лола Рибар, Скопје | 702 | 0.31 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv000811 | K5 | ул. Венијамин Мачуковски бб, зад DDStore, Скопје | 610 | 0.41 | K5: wrong object on the right street |
| dv001400 | K2 | ул. Козар број 22, Ѓорче Петров | 575 | 0.45 | K2: wrong street (typo or look-alike street name) |
| dv000921 | K5 | ул. Благоја Стефковски бб, зад Рептил Маркет - Маџари, Општина Гази Баба | 530 | 0.49 | K5: wrong object on the right street |
| dv000607 | K4 | Булевар Црвена Армија, Скопје | 414 | 0.62 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv001426 | K5 | ул. Благоја Стефковски бб, зад Рептил Маркет - Маџари, Скопје | 393 | 0.64 | K5: wrong object on the right street |
| dv000578 | K5 | ул. Благоја Стефковски бб, до Бомиро | 381 | 0.65 | K5: wrong object on the right street |
| dv000531 | K5 | ул. Vladimir Komarov бб, до Astra Café, Скопје | 366 | 0.67 | K5: wrong street or wrong landmark |
| dv000851 | K4 | ул. 29. Ноември, Центар | 351 | 0.68 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv001069 | K2 | ул. Лрдан Чпоела бр. 75, Чаир | 345 | 0.69 | K2: wrong street (typo or look-alike street name) |
| dv000621 | K5 | ул. Мирослав Крлежа бб, спроти Ani | 335 | 0.70 | K5: wrong object on the right street |
| dv000099 | K2 | улица Мишеска број 19, Драчево | 325 | 0.71 | K2: wrong street (typo or look-alike street name) |
| dv000569 | K5 | Исаија Мажовски бб, кај Јокер | 320 | 0.72 | K5: wrong object on the right street |
| dv000763 | K3 | ulica 9-ti Maj 2, 1000 Skopje | 272 | 0.77 | K3: right street, wrong number or duplicate |
| dv000203 | K1 | улица Димитрија Чуповски бр. 22, Скопје | 250 | 0.79 | K1: wrong street (typo or look-alike street name) |
| dv000174 | K5 | ул. Разловечко Востание бб, спроти Специјал, Карпош | 229 | 0.81 | K5: wrong object on the right street |
| dv000445 | K5 | ул. Јордан Хаџиконстантинов Џинот бб, спроти Костарика, Скопје | 212 | 0.83 | K5: wrong object on the right street |
| dv000020 | K2 | улица Коста Абрашев. бр. 3 | 175 | 0.87 | K2: right street, wrong number or duplicate |
| dv000447 | K1 | Ташко Караџа бр. 12, Скопје | 173 | 0.87 | K1: right street, wrong number or duplicate |
| dv000396 | K1 | Драчевска број 44, Драчево | 167 | 0.88 | K1: right street, wrong number or duplicate |
| dv000367 | K5 | ул. Методија Шаторов-Шарло бб, кај Авијатор, Скопје | 166 | 0.88 | K5: wrong object on the right street |
| dv001278 | K1 | ул. 8. Септември 13, Скопје | 164 | 0.88 | K1: right street, wrong number or duplicate |
| dv000630 | K5 | ул. Методија Шаторов-Шарло бб, зад Equilibrium, Скопје | 163 | 0.88 | K5: wrong object on the right street |
| dv000508 | K5 | Boulevard 8mi September бб, зад Спортски Центар Борис Трајковски | 150 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000304 | K5 | ул. Сердарот бб, до Brickyard 365, Општина Кисела Вода | 149 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000971 | K5 | ул. Прашка бб, до СУГС Георги Димитров | 149 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000019 | K5 | Мице Козар бб, до Сагудати улица, Ѓорче Петров | 149 | 0.90 | K5: wrong object on the right street |
| dv001456 | K5 | ул. Франц Прешерн бб, зад влае станица, Карпош | 147 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv001019 | K5 | ул. Франц Прешерн бб, кај Амбуланта Влае, Скопје | 147 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000868 | K5 | ул. Владимир Комаров бб, до еквестријан, Аеродром | 147 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000004 | K5 | ул. Горан Стефановски бб, спроти Dolce International Hotel, Центар | 147 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv001025 | K5 | ул. 11 Октомври бб, зад Гранит АД Скопје, Центар | 146 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000705 | K5 | ул. Варшавска бб, кај ПСУ „Јахја Кемал“, Скопје | 146 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000493 | K5 | ул. Златко Шнајдер бб, кај Магнетна Резонанца | 146 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |
| dv000519 | K5 | ул. Кукушка бб, кај MG Tattoo & Piercing Studio, Скопје | 145 | 0.90 | K5: returned the landmark itself (target 20-150 m away) |

# After: Hybrid (IR + KG)

## Hybrid: the 50 worst dev queries (total loss over all 1500 queries = 10.2 points; these 50 = 9.0)

| category | queries | points lost |
|---|---|---|
| K5: wrong object on the right street | 24 | 1.42 |
| K5: wrong street or wrong landmark | 6 | 0.35 |
| K1: right street, wrong number or duplicate | 5 | 0.50 |
| K4: old/Albanian name resolves to another street or a same-named one elsewhere | 4 | 0.51 |
| K2: wrong street (typo or look-alike street name) | 3 | 2.55 |
| K2: interpolated/medoid point, number or street not in gazetteer | 2 | 2.00 |
| K3: right street, wrong number or duplicate | 2 | 0.29 |
| K1: wrong street (typo or look-alike street name) | 2 | 0.29 |
| K6: other POI with a similar or identical name (chain / branch) | 1 | 1.00 |
| K2: right street, wrong number or duplicate | 1 | 0.13 |

| id | K | query | d (m) | s | category |
|---|---|---|---|---|---|
| dv000919 | K2 | ул. Трдор Алекс. бр. 62, Скопје | 7476 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001000 | K2 | ул. Вале бр. 24 | 10328 | 0.00 | K2: interpolated/medoid point, number or street not in gazetteer |
| dv001035 | K6 | ДИМ 21 Маркет, Скопје | 8458 | 0.00 | K6: other POI with a similar or identical name (chain / branch) |
| dv001380 | K2 | ул. Ваандовска бр. 2, Скопје, Гази Баба | 4795 | 0.00 | K2: wrong street (typo or look-alike street name) |
| dv001496 | K2 | Улиа 5 бр. 7, Скопје, Ѓорче Петров | 2265 | 0.00 | K2: interpolated/medoid point, number or street not in gazetteer |
| dv001400 | K2 | ул. Козар број 22, Ѓорче Петров | 575 | 0.45 | K2: wrong street (typo or look-alike street name) |
| dv001185 | K4 | Булевар Едвард Кардељ, Гази Баба | 303 | 0.73 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv000763 | K3 | ulica 9-ti Maj 2, 1000 Skopje | 272 | 0.77 | K3: right street, wrong number or duplicate |
| dv000203 | K1 | улица Димитрија Чуповски бр. 22, Скопје | 250 | 0.79 | K1: wrong street (typo or look-alike street name) |
| dv000020 | K2 | улица Коста Абрашев. бр. 3 | 175 | 0.87 | K2: right street, wrong number or duplicate |
| dv000447 | K1 | Ташко Караџа бр. 12, Скопје | 173 | 0.87 | K1: right street, wrong number or duplicate |
| dv000396 | K1 | Драчевска број 44, Драчево | 167 | 0.88 | K1: right street, wrong number or duplicate |
| dv001278 | K1 | ул. 8. Септември 13, Скопје | 164 | 0.88 | K1: right street, wrong number or duplicate |
| dv000851 | K4 | ул. 29. Ноември, Центар | 152 | 0.89 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv000008 | K5 | ул. Божидар Аџија бб, до Magic House | 146 | 0.90 | K5: wrong object on the right street |
| dv000921 | K5 | ул. Благоја Стефковски бб, зад Рептил Маркет - Маџари, Општина Гази Баба | 139 | 0.91 | K5: wrong object on the right street |
| dv000448 | K5 | ул. Перо Наков бб, до Киа Македонија, Гази Баба | 129 | 0.92 | K5: wrong object on the right street |
| dv001049 | K1 | ул. Ферид Заири 29, Чаир | 128 | 0.92 | K1: wrong street (typo or look-alike street name) |
| dv000709 | K1 | Мара Јосифовска бр. 12 | 123 | 0.92 | K1: right street, wrong number or duplicate |
| dv000971 | K5 | ул. Прашка бб, до СУГС Георги Димитров | 121 | 0.93 | K5: wrong object on the right street |
| dv000352 | K5 | Булевар Водњанска бб, кај Мр. Шмек, Центар | 121 | 0.93 | K5: wrong object on the right street |
| dv000362 | K5 | Перо Наков бб, зад Галениум Фарм, Скопје | 117 | 0.93 | K5: wrong street or wrong landmark |
| dv000658 | K4 | ул. Фуштанска, Гази Баба | 117 | 0.93 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv000554 | K5 | ул. 9 maj бб, кај ТИМСТ Камини, Скопје | 115 | 0.93 | K5: wrong street or wrong landmark |
| dv001477 | K5 | Џон Кенеди бб, спроти Детска Градинка Снежана, Чаир | 114 | 0.93 | K5: wrong object on the right street |
| dv000961 | K5 | ул. Бледски Договор бб, кај Паркинг ГОБ „8-ми Септември“, Скопје | 111 | 0.94 | K5: wrong object on the right street |
| dv000330 | K4 | Булевар Едвард Кардељ 22, 1000 Скопје | 111 | 0.94 | K4: old/Albanian name resolves to another street or a same-named one elsewhere |
| dv000848 | K5 | ул. Борка Талески-Модерното бб, кај Fat Kitchen Bistro, Скопје | 109 | 0.94 | K5: wrong object on the right street |
| dv000541 | K5 | Булевар Илинден бб, до Хотел Скопје, Скопје | 106 | 0.94 | K5: wrong object on the right street |
| dv000383 | K5 | ул. Никола Малешевски бб, зад ОУ Васил Главинов, Скопје | 105 | 0.94 | K5: wrong object on the right street |
| dv001017 | K5 | Христо Татарчев бб, кај Quatro Caffe, Кисела Вода | 104 | 0.94 | K5: wrong object on the right street |
| dv000439 | K5 | ул. Рузвелтова бб, до Скадарлија | 103 | 0.94 | K5: wrong street or wrong landmark |
| dv000995 | K5 | ул. Пандил Шишков бб, кај Делиција | 103 | 0.94 | K5: wrong street or wrong landmark |
| dv000407 | K5 | ул. Бапчор бб, спроти Цибус маркет, Скопје | 103 | 0.94 | K5: wrong object on the right street |
| dv000819 | K5 | Георги Димитров бб, спроти Бентен-Пан, д.о.о., Скопје | 102 | 0.94 | K5: wrong street or wrong landmark |
| dv000713 | K5 | ул. Коста Новаковиќ бб, до Црква Свети Илија, Скопје | 102 | 0.95 | K5: wrong object on the right street |
| dv001115 | K3 | ul. 16 Makedonska Brigada br. 3, Skopje | 100 | 0.95 | K3: right street, wrong number or duplicate |
| dv000705 | K5 | ул. Варшавска бб, кај ПСУ „Јахја Кемал“, Скопје | 98 | 0.95 | K5: wrong object on the right street |
| dv001263 | K5 | ул. Бапчор бб, до Цибус маркет, Скопје | 97 | 0.95 | K5: wrong object on the right street |
| dv000826 | K5 | ул. Иван Цанкар бб, до Росица, Скопје | 97 | 0.95 | K5: wrong object on the right street |
| dv001285 | K5 | ул. Методија Андонов Ченто бб, зад Римес | 96 | 0.95 | K5: wrong object on the right street |
| dv001378 | K5 | Благоја Стефковски бб, кај Сервис Петрол, Гази Баба | 94 | 0.95 | K5: wrong object on the right street |
| dv000019 | K5 | Мице Козар бб, до Сагудати улица, Ѓорче Петров | 94 | 0.95 | K5: wrong object on the right street |
| dv000840 | K1 | ул. Шиндаровска бр. 24, Кисела Вода | 94 | 0.95 | K1: right street, wrong number or duplicate |
| dv000181 | K5 | Божидар Аџија бб, до Симпл., Скопје | 94 | 0.95 | K5: wrong object on the right street |
| dv000558 | K5 | ул. Васко Карангелески бб, спроти ОУГС Љубен Лапе, Скопје | 93 | 0.95 | K5: wrong object on the right street |
| dv000472 | K5 | Bulevar Kočo Racin бб, кај Тобако Корнет, Скопје | 93 | 0.95 | K5: wrong street or wrong landmark |
| dv001001 | K5 | ул. Иван Цанкар бб, спроти KAJ 61 KAFANA, Скопје | 92 | 0.96 | K5: wrong object on the right street |
| dv001189 | K5 | Џон Кенеди бб, кај Te Flladi | 92 | 0.96 | K5: wrong object on the right street |
| dv000357 | K5 | ул. Благоја Стефковски бб, до Автостакла Формула95 | 89 | 0.96 | K5: wrong object on the right street |


## What changed between the two lists, by cause

| cause | pure | hybrid |
|---|---|---|
| house number absent from the gazetteer, exact number on another street | invisible on dev (the generator only asks for existing numbers); on `missnum` pure scores 0.689, hybrid 0.910 | interpolation on the street the query names |
| K5: landmark returned instead of the target | 11 of the worst 50 plus 14 on the right street | radius-150 m SPARQL, medoid of the street objects |
| K4 old name or K7 Albanian name resolves to the wrong street | 4 of the worst 50 (2.4 points) | the street entity carries the aliases; exact-name street beats a fuzzy one (0.5 points) |
| place record outscores a same-named school | not on dev; seen on the hand-written probe `ОУ Гоце Делчев, Аеродром` | place margin 0.30 (K2 .983 -> .986 on dev also came from this) |
| typo in the street name, no close street | 8 queries, 6.2 points | 5 queries, 4.5 points: not solved |
