# Collection log: real-world Skopje address evaluation set

Date: 2026-12-16. Output: `data/real/real_addresses.csv` (50 rows) -> `data/real/real.jsonl`, `data/real/real_key.jsonl` via `python -m scripts.make_real_set`.

## Method

1. Organisation websites (contact pages, footers) and one official registry-style page per candidate were located with web search and direct fetches. Discovery started from two sources: (a) the `website` tag of OSM objects in `data/processed/gazetteer.jsonl` (about 680 mapped POIs with a website; homepages and contact-like links were fetched and scanned for the OSM street name), and (b) the websites of the ten municipalities, ministries and a few other institutions fetched directly. The project predictor and its outputs were never run or read.
2. Every `text` is the address as printed on the page. Line breaks in the HTML were replaced by a single space (e.g. a street line followed by a "1000 Скопје" line); nothing else was changed (quotes, spelling, `бб`, landmarks, mixed scripts kept). All 50 strings were re-checked on 2026-12-16 as a whitespace-normalised substring of a fresh raw fetch of the cited URL.
3. Truth coordinates come only from OpenStreetMap (`data/processed/gazetteer.jsonl`, and the raw PBF `data/macedonia-261212.osm.pbf` read-only with pyosmium): the object matched by the organisation's name. Nodes use the node position; ways use the shapely centroid of the way's nodes (recomputed from the PBF; the gazetteer's own lat/lon for ways differs by up to 47 m, so it was not used); the one relation uses the gazetteer point (checked against the page's map embed). A match was accepted only if the OSM object's addr:street/addr:housenumber agree with the published address, or (rows flagged below) the organisation's own page prints or embeds coordinates within about 100 m of the OSM point. No geocoder was used.
4. Organisation name in the entries below is the OSM `name` of the matched object.

## Entries

### 1. Општина Аеродром (Аеродром, office)
- Text used: `Бул. Јане Сандански бр.109Б, Општина Аеродром, 1000 Скопје`
- Source URL: https://aerodrom.gov.mk/
- Page excerpt (verbatim, whitespace collapsed): `12 Република Северна Македонија Општина Аеродром Информации Бул. Јане Сандански бр.109Б, Општина Аеродром, 1000 Скопје +389 2 2400-970 +389 2 2401-546 [email protected] Работно в`
- OSM object: `node/4379227306` -> 41.985058, 21.467775
- Verification: OSM name 'Општина Аеродром'; addr:street=Булевар Јане Сандански addr:housenumber=109b agree with page

### 2. Општина Ѓорче Петров (Ѓорче Петров, office)
- Text used: `ул. Ѓорче Петров бр.22, 1000, Скопје`
- Source URL: https://opstinagpetrov.gov.mk/
- Page excerpt (verbatim, whitespace collapsed): `ISO 9001:2015 CAF Effective User КОНТАКТ ИНФОРМАЦИИ Адреса: ул. Ѓорче Петров бр.22, 1000, Скопје Телефон: +389 02 2044411 e-mail: kontakt@opstinagpetrov.gov`
- OSM object: `way/1325554835` -> 42.008016, 21.364872
- Verification: OSM addr:street Ѓорче Петров, housenumber 22 agree; page embed centre 42.008045, 21.365302 is 36m from the OSM point

### 3. Општина Карпош (Карпош, office)
- Text used: `ул. Никола Русински бр.11`
- Source URL: https://karpos.gov.mk/
- Page excerpt (verbatim, whitespace collapsed): `атност Контакт Место : Општина Карпош , Македонија Адреса : ул. Никола Русински бр.11 Тел. 02/3055-901 | 02/3055-902 e-mail: kontakt@karpos.gov.m`
- OSM object: `way/548204281` -> 42.004584, 21.394031
- Verification: OSM name 'Општина Карпош'; addr:street=Никола Русински addr:housenumber=11 agree with page

### 4. Министерство за образование и наука (Центар, office)
- Text used: `ул. Св.Кирил и Методиј 54, 1000 Скопје, Република Северна Македонија`
- Source URL: https://www.mon.gov.mk/
- Page excerpt (verbatim, whitespace collapsed): `v:not(:last-child)]:mb-2 md:[&>div:not(:last-child)]:mb-3"> ул. Св.Кирил и Методиј 54, 1000 Скопје, Република Северна Македонија contact@mon.gov.mk +389(0)2 311 7896 Facebook https://uslug`
- OSM object: `node/13894845303` -> 41.993577, 21.423971
- Verification: OSM name 'Министерство за образование и наука'; addr:street=Св. Кирил и Методиј addr:housenumber=54 agree with page

### 5. Влада на Република Северна Македонија (Центар, office)
- Text used: `Булевар „Илинден“ број 2, 1000 Скопје, Република Северна Македонија`
- Source URL: https://vlada.mk/
- Page excerpt (verbatim, whitespace collapsed): `mb-2 md:[&>div:not(:last-child)]:mb-3"> MKD iso certificate Булевар „Илинден“ број 2, 1000 Скопје, Република Северна Македонија info@vlada.gov.mk Facebook Instagram Twitter / X Youtube Yo`
- OSM object: `way/32855407` -> 42.000619, 21.428542
- Verification: OSM name 'Влада на Република Северна Македонија'; addr:street=Булевар Илинден addr:housenumber=2 agree with page

### 6. Министерство за финансии (Центар, office)
- Text used: `ул. Даме Груев бр.12, 1000 Скопје, Република Северна Македонија`
- Source URL: https://www.finance.gov.mk/
- Page excerpt (verbatim, whitespace collapsed): `v:not(:last-child)]:mb-2 md:[&>div:not(:last-child)]:mb-3"> ул. Даме Груев бр.12, 1000 Скопје, Република Северна Македонија +389(0)2 3255 300 finance@finance.gov.mk Facebook Twitter /`
- OSM object: `way/902213605` -> 41.992845, 21.429231
- Verification: OSM name 'Министерство за финансии'; addr:street=Даме Груев addr:housenumber=12 agree with page

### 7. Министерство за култура и туризам (Центар, office)
- Text used: `Ул. Ѓуро Ѓаковиќ бр. 61, 1000 Скопје, Република Северна Македонија`
- Source URL: https://www.kultura.gov.mk/
- Page excerpt (verbatim, whitespace collapsed): `v:not(:last-child)]:mb-2 md:[&>div:not(:last-child)]:mb-3"> Ул. Ѓуро Ѓаковиќ бр. 61, 1000 Скопје, Република Северна Македонија +389(0)2 3240 604 +389(0)2 3240 605 info@kultura.gov.mk Fac`
- OSM object: `way/123008849` -> 42.000365, 21.421815
- Verification: street way/16664489 (Мирослав Крлежа) has old_name=Ѓуро Ѓаковиќ, which is the name the page uses; housenumber 61 and ministry name agree

### 8. Универзитет „Св. Кирил и Методиј“ (Центар, school)
- Text used: `Бул. „Гоце Делчев“ бр. 9, 1000 Скопје, Република Северна Македонија`
- Source URL: https://www.ukim.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `диј“ во Скопје Ss. Cyril and Methodius University in Skopje Бул. „Гоце Делчев“ бр. 9, 1000 Скопје, Република Северна Македонија ukim@ukim.edu.mk 3293-293 (централа) ‎‎‎‎‎‎‎ Поранешна веб `
- OSM object: `way/16669251` -> 42.000054, 21.443229
- Verification: OSM name 'Универзитет „Св. Кирил и Методиј“'; addr:street=Булевар Гоце Делчев addr:housenumber=9 agree with page

### 9. Народна банка на Република Северна Македонија (Центар, bank)
- Text used: `бул. „Кузман Јосифовски-Питу" бр. 1, 1000 Скопје, Република Северна Македонија`
- Source URL: https://www.nbrm.mk/
- Page excerpt (verbatim, whitespace collapsed): `02-3215-477 02-3235-146 Централен факс: 02-3108-357 Адреса: бул. „Кузман Јосифовски-Питу" бр. 1, 1000 Скопје, Република Северна Македонија За Народна банка За нас Организација Кариера Контакт Корисн`
- OSM object: `node/371129575` -> 41.993666, 21.442874
- Verification: OSM name 'Народна банка на Република Северна Македонија'; addr:street=Булевар Кузман Јосифовски Питу addr:housenumber=1 agree with page

### 10. Амбасада на Република Србија (Центар, embassy)
- Text used: `Самоилова 34, 1000 Скопје, Северна Македонија`
- Source URL: https://skopje.mfa.gov.rs/ambasada/kontakt
- Page excerpt (verbatim, whitespace collapsed): `т АМБАСАДА РЕПУБЛИКЕ СРБИЈЕ У РЕПУБЛИЦИ СЕВЕРНОЈ МАКЕДОНИЈИ Самоилова 34, 1000 Скопје, Северна Македонија Радно време: понедељак - петак од 08:30 до 16:30 часова Тел`
- OSM object: `way/474874676` -> 42.004086, 21.434150
- Verification: OSM name 'Амбасада на Република Србија'; addr:street=Самоилова addr:housenumber=34 agree with page

### 11. Амбасада на Албанија (Чаир, embassy)
- Text used: `Ambasada Shqiptare Rr.Slavej Planina, nr.2 1000 Shkup, Republika e Maqedonisë së Veriut`
- Source URL: https://ambasadat.gov.al/north-macedonia
- Page excerpt (verbatim, whitespace collapsed): `imedia Foto Galeri Video Galeri # Language switcher Kontakt Ambasada Shqiptare Rr.Slavej Planina, nr.2 1000 Shkup, Republika e Maqedonisë së Veriut embassy.skopje@mfa.gov.al +389 2 3246726 Close-Accesibility`
- OSM object: `way/378443087` -> 42.003384, 21.435160
- Verification: OSM name 'Амбасада на Албанија'; addr:street=Славеј Планина addr:housenumber=2 agree with page

### 12. Амбасада на Косово (Центар, embassy)
- Text used: `Rr. Samoilova 136 / 1000 Shkup, Maqedonia e Veriut`
- Source URL: https://ambasadat.net/Maqedonia-e-Veriut
- Page excerpt (verbatim, whitespace collapsed): ` Kërçovë, Dibër, Manastir, Resnjë, Krushevë dhe Prilep. .sk Rr. Samoilova 136 / 1000 Shkup, Maqedonia e Veriut +389 2 32 90 320 Nr. emergjent +389 75 448 220 embassy.mace`
- OSM object: `way/359242634` -> 42.008272, 21.431169
- Verification: OSM name 'Амбасада на Косово'; addr:street=Самоилова addr:housenumber=136 agree with page

### 13. Јавно обвинителство на Македонија (Центар, office)
- Text used: `Кеј Димитар Влахов бб 1000 Скопје`
- Source URL: https://jorm.gov.mk/kontakt/
- Page excerpt (verbatim, whitespace collapsed): `едонија Јавно обвинителство на Република Северна Македонија Кеј Димитар Влахов бб 1000 Скопје технички секретар: +389 76 304-986 Вишо јавно обвинителство`
- OSM object: `way/229930498` -> 41.996266, 21.436259
- Verification: OSM name 'Јавно обвинителство на Македонија'; addr:street=Кеј Димитар Влахов addr:housenumber=бб agree with page

### 14. Албански Театар (Чаир, other)
- Text used: `ул. Никола Мартиновски бр.41 - Скопје`
- Source URL: https://www.teatri.mk/mk/
- Page excerpt (verbatim, whitespace collapsed): ` и култура. Повеќе Албански Театар Скопје contact@teatri.mk ул. Никола Мартиновски бр.41 - Скопје +389 2 3124 207 За нас Раководство Управен одбор Администра`
- OSM object: `way/35996507` -> 42.004466, 21.438428
- Verification: OSM name 'Албански Театар'; addr:street=Никола Мартиновски addr:housenumber=41 agree with page

### 15. Pastel Wine & Dine (Центар, restaurant)
- Text used: `бул. Св. Климент Охридски 66, Скопје (спроти театар Комедија)`
- Source URL: http://pastel.mk/
- Page excerpt (verbatim, whitespace collapsed): `ие ќе го доставиме до Вашата врата ВИДИ МЕНИ Пастел Нарачки бул. Св. Климент Охридски 66, Скопје (спроти театар Комедија) од понеделник до сабота * * * Нарачки на телефон +389 (70) `
- OSM object: `node/1751563134` -> 41.994765, 21.424525
- Verification: OSM name 'Pastel Wine & Dine'; addr:street=Булевар Климент Охридски addr:housenumber=66 agree with page

### 16. Кафана "Дебар Маало" (Центар, restaurant)
- Text used: `Живко Чинго 5, Skopje 1000`
- Source URL: https://kafanadebarmaalo.com/en
- Page excerpt (verbatim, whitespace collapsed): `raditional Macedonian cuisine. Hours 09:00 - 01:00 Location Живко Чинго 5, Skopje 1000 Phone +389 71 279 660 Our Menu Explore our traditional spec`
- OSM object: `node/5813417254` -> 42.000778, 21.420115
- Verification: OSM name 'Кафана "Дебар Маало"'; addr:street=Живко Чинго addr:housenumber=5 agree with page

### 17. Кафе „Дабов“ (Карпош, restaurant)
- Text used: `Скопие, ул. Њуделхиска 6, лок. 9`
- Source URL: https://dabov.coffee/contacts
- Page excerpt (verbatim, whitespace collapsed): ` Město +420 776 800 144 франчайз партньор Северна Македония Скопие, ул. Њуделхиска 6, лок. 9 +389 78 22 3441 франчайз партньор Швеция Гьотеборг, Götaver`
- OSM object: `node/11217843459` -> 41.997678, 21.405719
- Verification: OSM addr:street field holds 'Њуделхиска бр.6 локал 9', agrees with page

### 18. Skopje City Mall (Карпош, shop)
- Text used: `Љубљанска 4`
- Source URL: https://skopjecitymall.mk/kontakt
- Page excerpt (verbatim, whitespace collapsed): ` Mall Работно време: понеделник – петок 9:00 – 17:00 Адреса Љубљанска 4 E-mail: info@skopjecitymall.mk Фиксен телефон: (+389) 2 325`
- OSM object: `way/189429723` -> 42.004596, 21.391866
- Verification: OSM name 'Skopje City Mall'; addr:street=Љубљанска addr:housenumber=4 agree with page

### 19. Optika Prizma (Аеродром, shop)
- Text used: `Бул. Видое Смилевски Бато бр.8, 1 кат`
- Source URL: https://www.optikaprizma.com.mk/
- Page excerpt (verbatim, whitespace collapsed): `евието Очила за сонце ЛОКАЦИИ И КОНТАКТ Ново Лисиче ТЦ Лиса Бул. Видое Смилевски Бато бр.8, 1 кат Пон–Саб 10:00–21:00 075 300 848 Насоки WhatsApp Viber Маџар`
- OSM object: `node/9480721492` -> 41.981066, 21.472889
- Verification: OSM addr Булевар Видое Смилевски Бато 8 agrees; page lists several branches, this is the Ново Лисиче/ТЦ Лиса branch

### 20. Мегамобил (Аеродром, shop)
- Text used: `ул. Владимир Комаров бр. 18а, 1000 Скопје`
- Source URL: https://www.megamobil.mk/
- Page excerpt (verbatim, whitespace collapsed): `ва Контакт Имате прашање? Јавете ни се на: +389 75 44 33 23 ул. Владимир Комаров бр. 18а, 1000 Скопје megamobil@yahoo.com Продавница: Понеделник - Петок од 08:00`
- OSM object: `node/13377756154` -> 41.988399, 21.453032
- Verification: OSM housenumber 18А1 vs page 18а; street and number agree

### 21. Quick Step Macedonia (Кисела Вода, shop)
- Text used: `ул. Антон Попов бр. 1, Скопје, Македонија`
- Source URL: https://quickstep.mk
- Page excerpt (verbatim, whitespace collapsed): `да НАШИОТ САЛОН ПОСЕТЕТЕ ГО НАШИОТ ПРОДАЖЕН САЛОН ВО СКОПЈЕ ул. Антон Попов бр. 1, Скопје, Македонија ВИДЕТЕ ПОВЕЌЕ Наша локација и контакт ул. Антон Попов бр. 1`
- OSM object: `node/14355533596` -> 41.987907, 21.432666
- Verification: OSM name 'Quick Step Macedonia'; addr:street=Антон Попов addr:housenumber=1 agree with page

### 22. Сетра ИТ Маркет (Кисела Вода, shop)
- Text used: `Ул. Димитар Гуштанов Бр. 30, 1050 Драчево`
- Source URL: https://setra.mk/
- Page excerpt (verbatim, whitespace collapsed): `Цените се со пресметан ДДВ Додај во кошница СЕТРА ИТ Маркет Ул. Димитар Гуштанов Бр. 30, 1050 Драчево +389 2 2720-777 | +389 70/226-264 Пон - Пет: 11:00 - 19:00 `
- OSM object: `way/1002163127` -> 41.939814, 21.516149
- Verification: OSM name 'Сетра ИТ Маркет'; addr:street=Димитар Гуштанов addr:housenumber=30 agree with page

### 23. Електрометал (Гази Баба, shop)
- Text used: `ул.Перо Наков бр.25`
- Source URL: https://elektrometal.mk/
- Page excerpt (verbatim, whitespace collapsed): `ограма за лојални купувачи-Правила и услови Контакт Адреса: ул.Перо Наков бр.25 Телефон: 02/2555 555 EMAIL: support@elektrometal.com.mk Тех`
- OSM object: `way/228748573` -> 41.997632, 21.483245
- Verification: OSM name 'Електрометал'; addr:street=Перо Наков addr:housenumber=25 agree with page

### 24. Евростил (Гази Баба, shop)
- Text used: `ул. Тајмишка, бр. 30, Железара 1000 Скопје, Македонија`
- Source URL: https://euro-stil.mk/
- Page excerpt (verbatim, whitespace collapsed): `олачиња (cookies) Контакт Мапа на сајтот Контакт информации ул. Тајмишка, бр. 30, Железара 1000 Скопје, Македонија +389 (02) 2619 611 | 2612 566 +389 070 312 964 info@euro-st`
- OSM object: `node/13961212052` -> 42.015994, 21.452987
- Verification: OSM name 'Евростил'; addr:street=Тајмишка addr:housenumber=30 agree with page

### 25. Визард Системи (Аеродром, company)
- Text used: `Црноризец Храбар 32, Скопје`
- Source URL: https://wizard.com.mk/
- Page excerpt (verbatim, whitespace collapsed): `ЕЖА СТАНИ ДИЛЕР Facebook Instagram Linkedin Youtube Адреса: Црноризец Храбар 32, Скопје Телефон: Техничко обезбедување: 075 282 727 | 02 246 9999 Б`
- OSM object: `node/14311054164` -> 41.978712, 21.468140
- Verification: OSM name 'Визард Системи'; addr:street=Црноризец Храбар addr:housenumber=32 agree with page

### 26. MATRIX (Бутел, company)
- Text used: `Скопје-Визбегово Ул.Качанички пат бб`
- Source URL: https://matrix.com.mk/
- Page excerpt (verbatim, whitespace collapsed): `тука Побарајте понуда --> Контакт Матрикс Главни канцеларии Скопје-Визбегово Ул.Качанички пат бб Тел.: +389 2 2642-764 automatrix@matrix.com.mk Latitude: 42`
- OSM object: `node/6029769185` -> 42.031634, 21.402209
- Verification: OSM addr:street 'Ul 1550' differs from page; position checked against 'Latitude: 42.031500, Longitude: 21.401711' printed on the page (44m apart)

### 27. ЕВН КЕЦ - Аеродром (Аеродром, company)
- Text used: `Бул. АСНОМ бр.19, 1000 Скопје`
- Source URL: https://elektrodistribucija.mk/About-us/Customer-Centers.aspx
- Page excerpt (verbatim, whitespace collapsed): `Херцеговина бр.17, 1000 Скопје, (мапа) КЕЦ Аеродром, Скопје Бул. АСНОМ бр.19, 1000 Скопје, (мапа) КЕЦ Тетово ул.Илирија бб (во Стопански двор), 1200 `
- OSM object: `way/187548517` -> 41.989166, 21.478541
- Verification: OSM addr Булевар АСНОМ 19 agrees; page lists customer centres, this is КЕЦ Аеродром

### 28. Голд (Чаир, hotel)
- Text used: `str. Boulevard Krste Misirkov no.13 Skopje 1000`
- Source URL: https://www.hotelgold.mk/
- Page excerpt (verbatim, whitespace collapsed): `ELUXE DOUBLE DOUBLE 80€ /night DELUXE DOUBLE DOUBLE Address str. Boulevard Krste Misirkov no.13 Skopje 1000 Reservation reservation@hotelgold.mk Telephone +389 23 220 `
- OSM object: `node/3832290373` -> 42.002140, 21.440153
- Verification: OSM name 'Голд'; addr:street=Булевар Крсте Мисирков addr:housenumber=13 agree with page

### 29. Хотел Порта (Аеродром, hotel)
- Text used: `Boulevard Jane Sandanski 77/1-44, Skopje`
- Source URL: https://hotelporta26.mk/
- Page excerpt (verbatim, whitespace collapsed): ` clean style presentation. Pages Home Rooms Contact Contact Boulevard Jane Sandanski 77/1-44, Skopje +389 71 355 551 info@hotelporta26.mk Copyright © 2026 | Pow`
- OSM object: `way/35541790` -> 41.989910, 21.454987
- Verification: OSM name 'Хотел Порта'; addr:street=Булевар Јане Сандански addr:housenumber=77/1-44 agree with page

### 30. Буши ресорт и спа (Чаир, hotel)
- Text used: `Kjurchiska 21, Skopje 1000 North Macedonia`
- Source URL: https://bushiresort.com/
- Page excerpt (verbatim, whitespace collapsed): `us Some coordinates and info, so we can always be in touch. Kjurchiska 21, Skopje 1000 North Macedonia info@bushiresort.com +389 2 312 5130 - Reservation & Help D`
- OSM object: `way/474869849` -> 42.001721, 21.436284
- Verification: OSM addr:street Кујунџиска 21 agrees (Latin Kjurchiska); page embed centre 42.001887, 21.436381 is 20m from the OSM point

### 31. Old Stone Hotel (Чаир, hotel)
- Text used: `Str. Lazar Tanev, No1 Skopje, North Macedonia`
- Source URL: https://oldstonehotel.com.mk/
- Page excerpt (verbatim, whitespace collapsed): `ed ads Reject All Accept Selected Accept All Privacy Policy Str. Lazar Tanev, No1 Skopje, North Macedonia +389 2 512 2800 info@oldstonehotel.com.mk Home Rooms Galler`
- OSM object: `way/1559869037` -> 42.001147, 21.435800
- Verification: OSM name 'Old Stone Hotel'; addr:street=Лазар Танев addr:housenumber=1 agree with page

### 32. Хотел и ресторан Кањон Матка (Сарај, hotel)
- Text used: `Str.1 nn Village Dolna Matka - Skopje, Republic of Macedonia`
- Source URL: https://www.canyonmatka.mk/
- Page excerpt (verbatim, whitespace collapsed): `l decor with large windows and plenty of amenities. Contact Str.1 nn Village Dolna Matka - Skopje, Republic of Macedonia +389 2 2052655 info@canyonmatka.mk Reception | Working hour`
- OSM object: `relation/19955268` -> 41.950299, 21.299289
- Verification: OSM has no addr tags; position checked against the page's Google embed (Canyon Matka pin 41.950325, 21.298669), 51m apart

### 33. Ресторан Ореов Лад (Сарај, restaurant)
- Text used: `Улица 20 Бр.5 , 1000 Скопје`
- Source URL: https://oreovlad.com.mk/
- Page excerpt (verbatim, whitespace collapsed): `Home - Oreov Lad Skip to content Адреса: Улица 20 Бр.5 , 1000 Скопје Работно време : Понеделник-Петок 10:00 - 00:00 / Петок-Неде`
- OSM object: `way/1375221508` -> 42.003338, 21.332375
- Verification: OSM addr:street Улица 20, housenumber 5 agree; page Google Maps place pin 42.0033, 21.332176 is 17m from the OSM point

### 34. СУГС Сарај (Сарај, school)
- Text used: `Rruga 2 Nr.20 Saraj, 1064 Shkup, Maqedonia e Veriut`
- Source URL: https://saraj.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `im personal dhe profesional për çdo nxënës. Facebook Adresa Rruga 2 Nr.20 Saraj, 1064 Shkup, Maqedonia e Veriut Email saraj_shkup@yahoo.com info@saraj.edu.mk Video Develop`
- OSM object: `way/1316188042` -> 42.003704, 21.327910
- Verification: OSM addr:street Улица 2, housenumber 20 agree (Rruga 2 Nr.20); OSM name:sq present

### 35. ООУ Вера Јоциќ (Гази Баба, school)
- Text used: `Ул.Разлошка бр.5б 1000 Скопје Општина Гази Баба Р. С. Македонија`
- Source URL: https://www.oouverajocikj.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `erajociksluzba@outlook.com веб: oouverajocikj.edu.mk Адреса Ул.Разлошка бр.5б 1000 Скопје Општина Гази Баба Р. С. Македонија Општинско Основно Училиште Вера Јоциќ Copyright © 2026 Вера`
- OSM object: `way/28220815` -> 41.995212, 21.508127
- Verification: OSM name 'ООУ Вера Јоциќ'; addr:street=Разлошка addr:housenumber=5б agree with page

### 36. ООУ Дане Крапчев (Гази Баба, school)
- Text used: `Ул. Маџари 9, Гази Баба, Скопје`
- Source URL: https://oudanekrapcev.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `ортски терени Контакт 🏫 ООУ „Дане Крапчев“ 📞 02 25 25 292 📍 Ул. Маџари 9, Гази Баба, Скопје Овластен застапник 👩‍🏫 Директор: Елизабета Темелковска 📩 ou`
- OSM object: `way/32669909` -> 42.003774, 21.503052
- Verification: OSM name 'ООУ Дане Крапчев'; addr:street=Маџари addr:housenumber=9 agree with page

### 37. ООУ Наум Наумовски Борче (Гази Баба, school)
- Text used: `Ул. Маџари бр. 25, Гази Баба – 1000, Скопје`
- Source URL: https://naumnaumovskiborce.edu.mk/kontakt/
- Page excerpt (verbatim, whitespace collapsed): `евски 📞 +389 2 2521 092 ✉️ naum_naumovski_borce@yahoo.com 📍 Ул. Маџари бр. 25, Гази Баба – 1000, Скопје Search for: Search Button Календар декември 2026 П В С Ч П `
- OSM object: `way/38071329` -> 41.998820, 21.499467
- Verification: OSM name 'ООУ Наум Наумовски Борче'; addr:street=Маџари addr:housenumber=25 agree with page

### 38. ООУ „Димитар Македонски“ (Аеродром, school)
- Text used: `улица „Ѓуро Малешевац” бр.2, Општина Аеродром, Скопје`
- Source URL: https://oudimitarmakedonski.edu.mk/mk/
- Page excerpt (verbatim, whitespace collapsed): `с ООУ „Димитар Македонски” се наоѓа во населбата Лисиче, на улица „Ѓуро Малешевац” бр.2, Општина Аеродром, Скопје. Изградено е во 1964 година со Решение бр.279 на Општинско `
- OSM object: `way/284540689` -> 41.973528, 21.476263
- Verification: OSM name 'ООУ „Димитар Македонски“'; addr:street=Ѓуро Малешевац addr:housenumber=2 agree with page

### 39. ООУ Страшо Пинџур (Ѓорче Петров, school)
- Text used: `ул. „Лука Геров“ бр.21, Општина „Ѓорче Петров“, Скопје`
- Source URL: https://ooustrasopindzurskopje.mk/index.php/kontakt
- Page excerpt (verbatim, whitespace collapsed): `orised Published: 25 October 2023 Hits: 722 КОНТАКТ адреса: ул. „Лука Геров“ бр.21, Општина „Ѓорче Петров“, Скопје е-пошта: This email address is being protected from spambot`
- OSM object: `way/121167696` -> 42.017858, 21.354611
- Verification: OSM name 'ООУ Страшо Пинџур'; addr:street=Лука Геров addr:housenumber=21 agree with page

### 40. ОУРЦ Иднина (Чаир, school)
- Text used: `II Македонска бригада бр.3, Општина Чаир, 1000 Скопје`
- Source URL: https://www.idnina.edu.mk/kontakt/
- Page excerpt (verbatim, whitespace collapsed): `оре за да ја испратите пораката. Контакт информации Адреса: II Македонска бригада бр.3, Општина Чаир, 1000 Скопје Телефон/Факс: +389 (0)2 2621 976 Е-пошта: Следете нè на Кон`
- OSM object: `way/175912096` -> 42.020853, 21.446362
- Verification: OSM addr:street Втора Македонска Бригада 3 agrees with page 'II Македонска бригада бр.3'

### 41. СУГС Никола Карев (Карпош, school)
- Text used: `Ул. Никола Русински бр.2, Скопје - Карпош`
- Source URL: https://www.nikolakarev.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `ектни активности Државна матура Пријави - Насилство Контакт Ул. Никола Русински бр.2, Скопје - Карпош +389 2 307 2773 nikkarev@yahoo.com © 2026 СУГС Гимназија „Н`
- OSM object: `way/548212321` -> 42.004412, 21.400261
- Verification: OSM name 'СУГС Никола Карев'; addr:street=Никола Русински addr:housenumber=2 agree with page

### 42. ООУ Петар Поп Арсов (Карпош, school)
- Text used: `ТРИФУН БУЗЕВ бб Карпош IV - Скопје`
- Source URL: https://ooupetarpoparsov.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `Карпош“ кој го сакаме Корисни линкови: Адреса на училиштето ТРИФУН БУЗЕВ бб Карпош IV - Скопје Copyright © 2024 OOU "Petar Pop Arsov"`
- OSM object: `way/577146046` -> 42.006458, 21.387909
- Verification: OSM name 'ООУ Петар Поп Арсов'; addr:street=Трифун Бузев addr:housenumber=ББ agree with page

### 43. СУГС Гимназија „Јосип Броз-Тито” (Центар, school)
- Text used: `ул. “Димитрија Чуповски” бр.27, 1000 Скопје`
- Source URL: https://josipbroztito.edu.mk/
- Page excerpt (verbatim, whitespace collapsed): `пска гимназија, со решение од 1 декември 1944 год. КОНТАКТ: ул. “Димитрија Чуповски” бр.27, 1000 Скопје +389 2 3214 314 ПОСЛЕДНА НОВОСТ ТЕРМИНИ ЗА ДОПОЛНИТЕЛНА НАС`
- OSM object: `way/899134885` -> 41.994354, 21.426209
- Verification: OSM name 'СУГС Гимназија „Јосип Броз-Тито”'; addr:street=Димитрије Чуповски addr:housenumber=27 agree with page

### 44. ООУ,,Киро Глигоров'' (Центар, school)
- Text used: `улица „ул. Aдам Мицкиевиќ “ бр.14, Центар, Скопје`
- Source URL: https://www.ooukirogligorov.edu.mk/location.php
- Page excerpt (verbatim, whitespace collapsed): ` Локација ИМЕ И АДРЕСА ООУ „Киро Глигоров“ - Скопје Адреса: улица „ул. Aдам Мицкиевиќ “ бр.14, Центар, Скопје e-mail: ooukirogligorov@yahoo.com Корисни линкови Сите прав`
- OSM object: `way/922175325` -> 41.992564, 21.414288
- Verification: OSM name 'ООУ,,Киро Глигоров'''; addr:street=Aдам Мицкиевиќ addr:housenumber=14 agree with page

### 45. Клиничла Болница Жан Митрев (Карпош, clinic)
- Text used: `Ул. Бледски договор бр.8, 1000 Скопје, Македонија`
- Source URL: https://zmc.mk/
- Page excerpt (verbatim, whitespace collapsed): ` Zan Mitrev Clinic Телефонски број: +389 2 3091 484 Адреса: Ул. Бледски договор бр.8, 1000 Скопје, Македонија Email: infosalter@zmc.mk За нас За болницата Одбор на дирек`
- OSM object: `way/408840915` -> 42.004132, 21.403454
- Verification: OSM name 'Клиничла Болница Жан Митрев'; addr:street=Бледски Договор addr:housenumber=8 agree with page

### 46. Клиничка Болница Аџибадем Систина (Карпош, clinic)
- Text used: `Скупи 5А, Скопје`
- Source URL: https://acibademsistina.mk/
- Page excerpt (verbatim, whitespace collapsed): `Аџибадем Систина 02 3099 500 callcenter@acibademsistina.mk Скупи 5А, Скопје Е-библиотека СПИСАНИЕ Е-КАТАЛОГ ИНФОРМАТИВНИ БРОШУРИ Публик`
- OSM object: `way/126355598` -> 42.013950, 21.404536
- Verification: OSM name 'Клиничка Болница Аџибадем Систина'; addr:street=Скупи addr:housenumber=5A agree with page

### 47. РеМедика (Гази Баба, clinic)
- Text used: `16-та Македонска Бригада бр.18, 1000 Скопје`
- Source URL: https://remedika.com.mk/
- Page excerpt (verbatim, whitespace collapsed): `04/03/2024 +389 2 2603 100 +389 72 443 200 Секој ден - 24/7 16-та Македонска Бригада бр.18, 1000 Скопје [email protected] [email protected] ПОЧЕТНА ЗАКАЖИ ПРЕГЛЕД `
- OSM object: `way/175293043` -> 42.008231, 21.459566
- Verification: OSM name 'РеМедика'; addr:street=16-та Македонска бригада addr:housenumber=18 agree with page

### 48. Институт за медицина на трудот на РСМ (Чаир, clinic)
- Text used: `Втора Македонска Бригада број 43, 1000 Скопје`
- Source URL: https://imt.mk
- Page excerpt (verbatim, whitespace collapsed): `онтакт +389 2 2621 428 institutzamedicinanatrudot@gmail.com Втора Македонска Бригада број 43, 1000 Скопје Пон- Пет 07:30-15:30 ч www.imt.mk © 2022 | Developed by Une`
- OSM object: `way/175912098` -> 42.021069, 21.447895
- Verification: OSM name 'Институт за медицина на трудот на РСМ'; addr:street=Втора Македонска Бригада addr:housenumber=43 agree with page

### 49. Македонски центар за меѓународна соработка (Карпош, ngo)
- Text used: `ул. „Никола Парапунов“ бр. 41А Скопје, Северна Македонија`
- Source URL: https://mcms.mk/mk/contact.html
- Page excerpt (verbatim, whitespace collapsed): `соработка Поштенски фах 55, 1060 Скопје, Северна Македонија ул. „Никола Парапунов“ бр. 41А Скопје, Северна Македонија Локација (мапа) Локација (Google Maps) Извршна канцеларија `
- OSM object: `node/5331029822` -> 42.007196, 21.383408
- Verification: OSM name 'Македонски центар за меѓународна соработка'; addr:street=Никола Парапунов addr:housenumber=41a agree with page

### 50. Градинка Орце Николов - Бисерчиња (Карпош, school)
- Text used: `ул. Разловечко востание бр. 20, Скопје`
- Source URL: https://gon.mk/kontakt/
- Page excerpt (verbatim, whitespace collapsed): ` бр. 1, Скопје 💎 Објект „Бисерчиња“ 📞 02 3075 852 📍 Адреса: ул. Разловечко востание бр. 20, Скопје 🏢 Контакт – Управа 📞 02 3072 016 📝 Контакт за уписи 📞 075 2`
- OSM object: `way/1379135601` -> 42.007736, 21.386685
- Verification: OSM name 'Градинка Орце Николов - Бисерчиња'; addr:street=Разловечко востание addr:housenumber=20 agree with page

## Excluded candidates (found a published address, left out)

- Општина Чаир (https://cair.gov.mk/ footer: "Hristijan Todorovski Karposh 5, Shkup 1000 RMV"): excluded, no confident location. The OSM townhall (way/175912104) carries Булевар Мајка Тереза 5, which disagrees, and the page has no map coordinates.
- Општина Сарај (https://saraj.gov.mk/ footer: "Adresa: Rr.Sloboda, nr.36 Saraj – Shkup"): excluded, no confident location. OSM townhall way/1000936466 is tagged Рекреативен центар бб; the page's embed centre (42.001352, 21.333663) is about 146 m from it, over the 100 m tolerance, and the address tags disagree.
- Општина Шуто Оризари (https://sutoorizari.gov.mk/?page_id=4200: "Ул.Хаџи Јован Шишко бр.36 1000, Скопје"): excluded, no confident location. OSM has no townhall object; the only named node ("Општина Шуто Оризари", node/470411597) is about 970 m from the street way Хаџи Јован Шишко. No page map found.
- Општина Бутел (https://opstinabutel.gov.mk/contact-1/): excluded, the fetched page contained no address text; OSM way/176293228 (Бутелска 4) could not be confirmed.
- Општина Кисела Вода (kiselavoda.gov.mk): excluded, the site fails certificate verification in this environment, so no address could be read from the official page.
- ОУ Исмаил Ќемали / SHFK Ismail Qemali (https://cair.gov.mk/?p=13323: "Metodija Mitevski pn, Shkup 1000 RMV"): excluded, no confident location. The two OSM objects with that name (way/957920007 at 41.527, 21.414 and way/1548987946 at 42.109, 21.103) are outside Skopje, so they are other schools of the same name.
- Аптека Виола Водњанска (https://www.viola.com.mk/: "Мајка Тереза бр.28, Скопје, 1000"): excluded, street differs from the OSM address (Булевар Водњанска 28, node/3832362529).
- Авицена (https://avicena.com.mk/: "ул. 1551 бр. 5Б Индустриска зона Визбегово"): excluded, OSM way/885569768 is tagged Момин Поток 79; the two do not agree.
- Хотел Њу Стар (http://newstar.com.mk: "Street 2, No. 160, Vizbegovo 1000 Skopje, North Macedonia"): excluded, OSM way/35041460 has no address tags and the page prints no coordinates.
- ООУ Лазо Трповски (https://www.lazotrpovski.edu.mk/: "Радика 9, Карпош, Скопје"): excluded, the OSM school way/32784330 has no housenumber, so the number cannot be confirmed.
- Канон Сенчо (newpages.com.mk directory page, not the organisation's own page), Ариљеметал (Перо Наков 110), BMW Service Bimmer (Јадранска магистрала 74): excluded, the OSM objects carry no housenumber to confirm.
- Not pursued, page could not be read: mk.usembassy.gov (HTTP 403), skopje.diplo.de, szkopje.mfa.gov.hu, gov.pl embassy page (certificate errors), bmeia.gv.at/oeb-skopje (404), mzv.sk (403), skopje.mae.ro (503), hotelarka.mk (timeout), www.stbanka.mk, www.tutunska.mk, www.komercijalnabanka.mk (DNS failures), zdravstvo.gov.mk (certificate).
- Verified (text found on the page and OSM address agrees) but left out only to limit the share of Центар/government rows and keep the set at 50: Министерство за надворешни работи (way/197382023), Министерство за внатрешни работи (way/176035080), Министерство за економија (way/38082534, Карпош), Фонд за здравствено осигурување (way/1001162494), Уставен суд (way/1562150985), Македонска филхармонија (way/230982226), Драмски театар (way/174144804), Музеј на Македонија (way/32812963), ТЦ Рамстор (way/28212841), Европа слаткарница (node/3484100379), Рагуза 360 (node/11385595748), Центар за јавно здравје (way/179747888), Алмак (node/13430840053). They can be added from the same cited pages if more rows are wanted.

## Limitations

- Selection bias: the organisations were found mostly through OSM `website` tags and ministry/municipal sites, so every row is for an organisation that is mapped in OSM with an address or a position that agrees with the page. Unmapped or wrongly mapped organisations are absent, and the organisers' hand-collected set will contain such addresses. The truth source is also the same OSM data the gazetteer is built from, so this set measures lookup of mapped objects, not recall on unmapped ones.
- Coverage: nine of ten municipalities. Шуто Оризари has no row (see exclusions); Бутел has 1, Ѓорче Петров 2, Кисела Вода 2, Сарај 3 (peripheral municipalities have few mapped organisations with web pages). Центар and Карпош still hold 22 of 50.
- Mostly clean published addresses: organisations that publish a street and number were easier to confirm than ones that write only a neighbourhood. Messy forms that did survive: `бб` (3 rows), a landmark ("спроти театар Комедија"), `лок.`, floor, "1050 Драчево", the old street name Ѓуро Ѓаковиќ, doubled "улица „ул. ...", 9 Latin-script rows (6 English/transliterated: Hotel Gold, Hotel Porta, Bushi, Old Stone Hotel, Canyon Matka, Debar Maalo; 3 Albanian with `Rr.`/`Nr.`/`Shkup`: Albanian embassy, Kosovo embassy, СУГС Сарај), Roman-numeral street names.
- Several ministries share a building; the three OSM nodes for Св. Кирил и Методиј 54 are within about 40 m of one another. The OSM point is the object's own position, not necessarily the entrance.
- Chains (Optika Prizma, ЕВН КЕЦ) publish several branches on one page; only the branch whose OSM address tags agree was used.
- Text was extracted from the HTML text layer; web pages can change after 2026-12-16.
- Rows whose page could not be re-fetched: none (all 50 re-fetched and matched on 2026-12-16).
- Drachevo ("1050 Драчево", Setra IT Market) is assigned to Кисела Вода by the gazetteer's municipality for that OSM object.
- The Matrix row uses OSM street 'Ul 1550' (not the page's Качанички пат бб); it is accepted on the page's own printed coordinates (42 m).
