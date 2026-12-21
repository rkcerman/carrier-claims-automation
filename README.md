# Automatizácia denných reklamácií u dopravcov

Automatizované denné zakladanie reklamácií u dopravcov pre zaseknuté zásielky v Mailshipe. Proces končí striktne založením reklamácie. Následná komunikácia a riešenie ostávajú na ľuďoch.

## Spustenie jedným príkazom

Funguje v ľubovoľnom termináli (bash, zsh, PowerShell, cmd), stačí mať nainštalované [uv](https://docs.astral.sh/uv/):

```bash
uv run --frozen python -m claims verify
```

Príkaz pri prvom spustení nainštaluje závislosti z `uv.lock` (jediný krok, ktorý potrebuje sieť) a potom postupne spustí testy, rozhodovací engine (`claims run`) a evaluáciu čítačky trackingu (`claims eval`). Samotná logika beží bez siete, API kľúča aj bežiaceho modelu, nad uloženou cache `eval/predictions_v1.json`; kľúč sa číta iba s prepínačom `--live`. Jednotlivé kroky sa dajú spustiť aj samostatne: `uv run pytest`, `uv run python -m claims run`, `uv run python -m claims eval`.

## Ako systém funguje

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/decision-tree-ai-dark.png">
  <img alt="Rozhodovací strom: osem kontrol od deduplikácie po reportéra; každá vetva končí SKIP, NEEDS_REVIEW alebo CREATE" src="docs/decision-tree-ai-light.png" width="700">
</picture>

✨ = jediný krok, kde môže vstúpiť AI (čítanie trackingovej stránky, keď retrack API nemá stav). Zdroj diagramu: [docs/decision-tree.mmd](docs/decision-tree.mmd).

Automatizácia beží raz denne o 07:30 pražského času. Pevné biznis pravidlá rieši klasický kód a AI model sa zapája výhradne na čítanie webových stránok dopravcov.

**1. Načítanie a vyčistenie podkladov**

Systém načíta aktuálne objednávky, existujúce reklamácie, maticu reportérov, vrátenia z WMS a pravidlá pre obe definície.

Zhodné duplicitné riadky z exportu sa spoja hneď na začiatku, rozporné idú na ručnú kontrolu. Ak vstupný súbor nemá očakávanú štruktúru, beh sa okamžite zastaví, aby nevznikli reklamácie z poškodených dát.

**2. Kontrola pevných pravidiel**

Pre každú objednávku klasický kód (bez AI) overí štyri otázky:

- Je objednávka v sledovanom stave dosť dlho (2 dni pri nevyzdvihnutí, 14 dní pri strate)?
- Nie je vylúčená spôsobom dopravy?
- Neexistuje už k nej reklamácia (vrátane konceptu) alebo vrátenie vo WMS?
- Vieme určiť správneho reportéra z matice alebo z histórie klienta?

Ak objednávke chýba číslo alebo reportér, systém ju neodhaduje, ale pošle ju na ručnú kontrolu.

**3. Overenie skutočného stavu u dopravcu *(jediné miesto, kde vstupuje AI)***

Stav v Mailshipe často mešká za realitou a zásielka už môže byť dávno doručená.

V produkcii preto systém každého kandidáta overí najprv cez Mailship retrack API (prototyp pracuje s dodanými HTML stránkami). Ak štruktúrovaný stav nie je k dispozícii, očistí trackingovú stránku dopravcu a pošle ju do **rozhodovacieho modelu** (odporúčame **Gemini Decision 2**), ktorý vyhodnotí, či je zásielka doručená, stále v preprave, vracia sa, alebo sa stav nedá určiť.

**4. Bezpečnostná brána a výsledné rozhodnutie**

Zmeškať oprávnenú reklamáciu je oveľa drahšie než vytvoriť jeden zbytočný koncept. Objednávka sa preto preskočí iba vtedy, keď si je model doručením alebo návratom zásielky istý aspoň na 90 %.

Každá objednávka tak dostane jedno z troch rozhodnutí s jasným dôvodom:

- `CREATE`: založiť reklamáciu,
- `SKIP`: reklamáciu nezakladať,
- `NEEDS_REVIEW`: odovzdať do denného prehľadu na kontrolu tímom.

**5. Postupné a bezpečné nasadenie**

Režim zápisu riadi jediný prepínač. Na začiatku systém len loguje svoje návrhy bez akéhokoľvek zápisu, neskôr zakladá koncepty na schválenie človekom a až po vyjasnení hraničných prípadov s reklamačným oddelením môže automaticky otvárať jednoznačné reklamácie straty.

Samotná komunikácia s dopravcom aj klientom ostáva plne na ľuďoch.

### Kde a prečo používame AI

Pevné pravidlá (dátumy, vylúčené dopravy, existujúce reklamácie či reportér) rieši klasický kód. Je lacnejší, stopercentne predvídateľný a ľahko testovateľný.

AI vstupuje iba pri čítaní trackingových stránok dopravcov. Každý dopravca má inú šablónu, jazyk aj grafiku a stránky sa časom menia, takže ručne písané parsery vyžadujú neustálu údržbu.

Namiesto klasického chatového LLM používame **rozhodovací model** (odporúčame **Gemini Decision 2**):

- vyberá striktne zo 4 definovaných stavov bez halucinovania voľného textu,
- vracia priamo pravdepodobnosť pre každú možnosť, vďaka čomu vieme nastaviť bezpečnostný prah 90 %,
- je rýchly (cca 250 ms) a lacný (cca $0,08 mesačne pri 1 500 stránkach).

### Čo vidí reklamačný tím po rannom behu

Tím nedostáva žiadny nový dashboard. Koncepty reklamácií (`CREATE`) vznikajú priamo v Mailshipe s krátkou poznámkou (*Def B · 18 dní · IN_TRANSIT 0,98 · odkaz*), takže ich pracovník za pár sekúnd potvrdí alebo zmaže. Prípady na kontrolu prídu hneď po dobehnutí úlohy o 07:30 v jednej krátkej rannej správe (Teams / e-mail) rozdelenej podľa akcie. Na dodaných dátach by vyzerala takto:

```text
Ranný prehľad reklamácií · 2. 11. 2026 (po behu 07:30, režim: draft)
- Nové koncepty v Mailshipe na kontrolu: 14 (4× Def A, 10× Def B)
- Doplniť reportéra pre klienta Nový klient Zeta: 2 objednávky (120005, 120122)
- Chýbajúce číslo objednávky v exporte (Hračky Epsilon, PN55100121): 1 záznam
- Staré koncepty od robota (> 3 dni bez akcie): 0
```

*Podrobný návrh architektúry, rizík a nasadenia je v [docs/design.pdf](docs/design.pdf).*

## Štruktúra repozitára

| Cesta | Obsah |
| --- | --- |
| `data/` | neupravené podklady zo zadania (vrátane `data/README.md` s doslovnými definíciami pre prompt `v1`) |
| `src/claims/` | `models.py`, `loaders.py`, `rules.py`, `cleaner.py`, `classifier.py`, `engine.py`, `evaluate.py`, `cli.py` |
| `tests/` | 50 jednotkových testov (pravidlá, prahová brána, deterministický engine, čistenie HTML/SVG, offline evaluácia) |
| `docs/design.pdf`, `docs/design.md` | **Časť 1:** návrh architektúry a bezpečného nasadenia (2 strany A4) |
| `docs/questions.md` | otvorené otázky pre reklamačné oddelenie a vývojárov Mailshipu pred produkciou |
| `eval/predictions_v1*.json` | zamrznutá hlavná cache (`google/gemini-decision-2`, kľúčovaná trojicou hashov) + porovnávacie `v1` cache (`drex_max_v2`, `nemotron_8b`) |
| `docs/eval-results.md` | generovaný evaluačný report z `python -m claims eval` |

## Referenčné počty nad podkladmi (33 vstupných riadkov)

Overené v `tests/test_engine.py` proti `data/tracking/labels.csv` a potvrdené v `python -m claims run` nad hlavnou cache (`google/gemini-decision-2`, prompt `v1`, prah `0,90`) s **0 rozdielmi**:

| Výsledok | Počet | Poznámka |
| --- | ---: | --- |
| `CREATE` (Def A, unverified) | **4** | `120001`, `120006`, `120007`, `120008` (vždy iba `draft`) |
| `CREATE` (Def B, verified) | **6** | `120101`, `120112`, `120114`, `120116`, `120118`, `120123` *(viď poznámku nižšie)* |
| `CREATE` (Def B, unverified) | **4** | `120110`, `120111`, `120113`, `120115` (chýbajúci/nejasný tracking, iba `draft`) |
| `NEEDS_REVIEW` | **3** | `orderId 63e494e9` (chýba číslo), `120005` a `120122` (chýba reportér) |
| `SKIP` | **15** | vylúčená doprava, nedosiahnuté okno, existujúca reklamácia/vrátenie, `DELIVERED` |
| Deduplikovaný riadok | **1** | presný duplikát riadku #21 pre `MS-2026-120101` |
| **Spolu** | **33** | **32 unikátnych rozhodnutí + 1 deduplikovaný riadok** |

*Mimo režimu `auto` vznikne nanajvýš `draft` a predvolený `dry_run` nezapisuje nič. Režim `auto` ostáva vypnutý až do zodpovedania otázky č. 1 nižšie, práve kvôli `120116` (v boxe), `120118` (neúspešný pokus) a `120123` (na rozvoze). Viď `docs/design.md`.*

### Súhrn evaluácie čítačky trackingu ([docs/eval-results.md](docs/eval-results.md))

| Model (`v1`) | Presnosť | Zmeškané reklamácie (`@0,90`) | Separácia skip | Separácia auto-open | Overené `IN_TRANSIT` (eval) | Priem. latencia | Cena (20 str. / 1 500/mes.) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `google/gemini-decision-2` *(hlavný)* | **20/20** | **0** | **9/9** (strop `0,2625`) | **9/9** (strop `0,0127`) | **9/9** | 251,8 ms | $0,0010 / **$0,0762** |
| `nace-ai/drex-max-v2` | **20/20** | **0** | **9/9** (strop `0,3561`) | **9/9** (strop `0,0067`) | 7/9 | 400,8 ms | $0,0006 / $0,0479 |
| `NVIDIA-Nemotron-3.5-Decision-8B-MLX-8bit` *(lokálny)* | 15/20 | 2 | 7/9 (strop `0,9619`) | 7/9 (strop `0,0675`) | 1/9 | 2522,3 ms | $0 (lokálne) |

Hlavné zistenia:

- **Doručto SVG funguje bez screenshotov:** oba silnejšie textové modely prečítali 4/4 inline `<svg>` časových osí aj pascu so susedom (`KV2026100115`) čisto z doslovného promptu `v1`. Lokálny 8B model (`15/20`) na to v jednom priechode nestačil, no overil zameniteľnosť `TrackingClassifier`.
- **Čistá separácia na prahu `0,90`:** pri Gemini má najrizikovejšia reklamovateľná stránka `P(skip) = 0,2625`, kým všetky preskočiteľné stránky sú `≥ 0,9147` a všetkých `9/9` `IN_TRANSIT` má istotu `≥ 0,9603`.
- **Ostávame pri doslovnom `v1`:** testovaný `v2` (s vetou o osobnom prevzatí) rozbil `DT9100124` (`DELIVERED → UNKNOWN`), lebo Doručto neuvádza meno preberajúceho, preto sme ho zahodili a nevkladali pravidlá zo vzorky.
- **Kalibrácia a DPA:** `20/20` na `n = 20` je diagnostika, nie štatistický dôkaz; prahy treba nakalibrovať po dopravcoch počas `dry_run` a v produkcii použiť priamu zmluvu s EU data residency a ZDR (`docs/design.pdf`).

## Prečo Python namiesto TypeScriptu

Preferovaný je TypeScript, lebo v ňom beží Mailship. Python som zvolil, lebo ho ovládam najlepšie a každý riadok kódu musím vedieť obhájiť. Pre Mailship to neznamená nový jazyk v jeho kóde: automatizácia je samostatná denná úloha, ktorá s Mailshipom komunikuje iba cez API, takže môže bežať ako vlastný kontajner. Ak by ju tím chcel mať v TypeScripte, jadro logiky (pravidlá, engine, čistenie HTML) má okolo 800 riadkov a testovacie dáta aj očakávané výsledky sa dajú prevziať 1:1, takže prepis je otázka dní, nie týždňov.

## Nejasnosti, predpoklady a zámerné zjednodušenia

- **Neaktuálny stav v Mailshipe (`tracking_delivered`):** Objednávky `MS-2026-120105`, `120117` a `120124` sú v `orders.json` stále `carrier_picked_up`, hoci dopravca potvrdzuje `DELIVERED`. Engine ich preskočí a do stavov v Mailshipe nezasahuje.
- **Def A + `IN_TRANSIT`:** Smeruje do `NEEDS_REVIEW` (`stale_status_picked_up`), nie do `SKIP`, aby zásielka prevzatá dopravcom neostala navždy neviditeľná pre Definíciu B.
- **Existujúce reklamácie:** Doslovné pravidlo zo zadania: akýkoľvek záznam v `complaints.json` (`draft`/`open`/`closed`) objednávku preskočí; uzavretú reklamáciu z iného dôvodu otvárame v `docs/questions.md`.
- **Prah istoty `0,90`:** Odvodený z pomeru ceny chýb (`P(DELIVERED) + P(RETURNING) ≥ C_miss / (C_miss + C_draft)`, cca `0,91` pri 10:1), nie naladený na `n = 20`. Kalibrácia natívnych skóre patrí do fázy `dry_run`.
- **Transparentnosť k evaluácii:** Pred napísaním `v1` som si prezrel všetkých 20 HTML stránok; prompt `v1` napriek tomu používa výhradne štyri doslovné definície z `data/README.md` bez príkladov z `labels.csv`.
- **Prehrávanie dát a prísne loadery:** `claims run` používa fixný čas behu zo zadania (`2026-11-02 07:30 Europe/Prague`) a loadery pri chybe schémy padajú nahlas.

## Čo je zámerne vynechané

- **Renderovanie screenshotov (napr. Doručto SVG):** inline `<svg>` ostáva v čistom HTML a oba silnejšie textové modely dali Doručto 4/4 bez renderovania.
- **Vybavovanie reklamácie po jej založení** (e-maily, komunikácia s dopravcom, zmena stavu objednávky v Mailshipe).
- **Ladenie 2-dňových a 14-dňových okien.**
- **Čisto JS tracking stránky:** v produkcii najprv priamo dátový endpoint dopravcu, headless prehliadač až ako posledná možnosť (dnes takéto stránky bezpečne padajú do `UNKNOWN`).
- **Detekcia zmeny tracking stránok:** pre každého dopravcu by sme ukladali štrukturálny odtlačok vyčistenej stránky (značky a triedy bez textu). Nový odtlačok spolu s poklesom istoty modelu alebo nárastom `UNKNOWN` spustí upozornenie a opätovnú evaluáciu na novej vzorke stránok daného dopravcu. Model zmenu prežije, ale tím sa o nej dozvie.

## Živé pregenerovanie predikcií (voliteľné)

Na bežné overenie netreba žiadny API kľúč. Ak chcete predikcie znova spustiť naživo (vyžaduje `OPENROUTER_API_KEY`):

```bash
uv run python -m claims eval --live --provider openrouter --model google/gemini-decision-2 --write-cache eval/predictions_v1.json
```

*(Bez `--write-cache` zapisuje `--live` do nového súboru s časovou značkou a nikdy neprepíše zamrznutú cache. Rovnaké rozhranie `TrackingClassifier` podporuje aj priamy adaptér `--provider gemini` a lokálny `--provider systemone`.)*

## Otvorené otázky pred produkciou

*(Rovnaký zoznam je aj samostatne v [docs/questions.md](docs/questions.md).)*

### Pre reklamačné oddelenie

1. **Úložná doba v boxe, rozvoz a neúspešný pokus:** Majú objednávky v stave `carrier_picked_up`, ktoré ešte čakajú v úložnej dobe výdajného boxu (`MS-2026-120116`, do 4. 11.), sú na rozvoze (`MS-2026-120123`) alebo čakajú na depe po neúspešnom pokuse na stránke bez dátumu (`MS-2026-120118`), zakladať 14-dňovú reklamáciu straty automaticky, alebo počkať na uplynutie úložnej doby / výsledok opakovaného doručenia?
2. **Noví klienti bez reportéra:** Aký je náhradný postup pre klienta, ktorý nemá záznam v matici `reporters.csv` ani žiadnu históriu reklamácií (`Nový klient Zeta`: `MS-2026-120005`, `MS-2026-120122`)?
3. **Vedľajšie efekty `draft` vs. `open`:** Spúšťa založenie konceptu (`draft`) alebo otvorenej reklamácie (`open`) v Mailshipe automatické e-maily či notifikácie klientovi, reportérovi alebo dopravcovi?
4. **Uzavretá reklamácia z iného dôvodu:** Zadanie preskočí každú objednávku so záznamom v `complaints.json` (tak je to aj implementované). Má **uzavretá** reklamácia z *iného* dôvodu (napr. uzavreté nevyzdvihnutie alebo poškodenie) blokovať neskoršiu reklamáciu straty na tej istej objednávke?
5. **Workflow pre `UNKNOWN` / neoverených kandidátov:** Pri prípadoch ako `KV2026100115` (prevzal sused), `EX7710113` (nenájdené u dopravcu) či `MS-2026-120111` (chýbajúce tracking číslo) preferuje tím predpripravené `draft` reklamácie, alebo samostatnú frontu na kontrolu?

### Pre vývojárov Mailshipu

1. **Sémantika `retrack` API:** Beží `retrack` synchrónne alebo asynchrónne? Aké má rate limity a možnosti dávkovania a aktualizuje stav objednávky ešte pred opätovným načítaním?
2. **Nemenné `clientId`:** Poskytuje Mailship stabilné `clientId`, aby dohľadávanie reportéra nezáviselo od meniteľného názvu klienta?
3. **Príčina anomálií v exportoch:** Prečo chodia záznamy s `orderNumber: null` (`orderId 63e494e9`), prázdnym dopravcom/URL (`MS-2026-120110`) a presnými duplikátmi riadkov (`MS-2026-120101` riadky #9 a #21)?
4. **GDPR / DPA obmedzenia:** Ktoré externé AI API a regióny sú schválené pod firemným DPA (EU data residency + Zero Data Retention) na spracovanie trackingových stránok dopravcov?
