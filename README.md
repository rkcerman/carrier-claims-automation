# Mailstep — Case Study (AI Automation Engineer)

Automatizované denné zakladanie reklamácií u dopravcov pre zaseknuté zásielky v Mailshipe. Proces končí striktne založením reklamácie — následná komunikácia a riešenie ostávajú na ľuďoch.

## Rýchle overenie jedným príkazom

Prvá inštalácia závislostí (vyžaduje sieť):

```bash
uv sync --frozen
```

Reprodukovateľné offline overenie (bez API kľúča a bez bežiaceho modelu — beží nad uloženou cache `eval/predictions_v1.json` a porovnávacími cache súbormi):

```bash
env -u GEMINI_API_KEY -u GOOGLE_API_KEY -u OPENROUTER_API_KEY bash -c 'uv run --frozen --offline pytest && uv run --frozen --offline python -m claims run && uv run --frozen --offline python -m claims eval'
```

Pre živé pregenerovanie predikcií cez OpenRouter (`POST /v1/decisions`, vyžaduje `OPENROUTER_API_KEY`) alebo lokálny TypeSafe System One server (oMLX / Ollama `POST /v1/systemone`):

```bash
uv run python -m claims eval --live --provider openrouter --model google/gemini-decision-2 --write-cache eval/predictions_v1.json
uv run python -m claims eval --live --provider systemone --write-cache eval/predictions_v1_nemotron_8b.json
```

*(Samotný prepínač `--live` vždy zapisuje do nového súboru s časovou značkou `eval/predictions_live_<ts>.json` a nikdy neprepíše zamrznutú cache. Priamy adaptér pre Google AI Studio `GeminiDecision2Adapter` je implementovaný za rovnakým rozhraním `TrackingClassifier` cez `--provider gemini`.)*

## Štruktúra repozitára

- `data/` — neupravené podklady zo zadania (vrátane `data/README.md`, odkiaľ pochádzajú doslovné definície stavov pre prompt `v1`).
- `src/claims/` — `models.py`, `loaders.py`, `rules.py`, `cleaner.py`, `classifier.py`, `engine.py`, `evaluate.py`, `cli.py`.
- `tests/` — jednotkové testy (50 testov): pravidlá, hraničné prípady prahovej brány, deterministický engine nad všetkými 33 riadkami, čistenie HTML/SVG a offline evaluačné metriky.
- `docs/design.pdf` & `docs/design.md` — **Časť 1: návrh architektúry a bezpečného nasadenia** (2 strany A4, v slovenčine).
- `docs/questions.md` — otvorené otázky pre reklamačné oddelenie a vývojárov Mailshipu pred produkciou.
- `eval/predictions_v1.json` — zamrznutá hlavná cache z `google/gemini-decision-2` cez OpenRouter `/v1/decisions` (kľúčovaná trojicou `(sha256(cleaned_html), prompt_sha256, model)`; bez surového HTML a bez HTTP hlavičiek) spolu s porovnávacími `v1` cache súbormi (`eval/predictions_v1_drex_max_v2.json`, `eval/predictions_v1_nemotron_8b.json`).
- `docs/eval-results.md` — generovaný report z `python -m claims eval` (20/20 na `google/gemini-decision-2`, tabuľka po stránkach s `P(skip)`, 4×4 matica zámen, dopad chýb, separácia skóre bez prahu, sweep prahov pre Def B, latencia/cena a porovnanie 3 modelov na `v1`).

## Referenčné počty nad podkladmi (33 vstupných riadkov)

Overené v `tests/test_engine.py` čisto proti slovníku z `data/tracking/labels.csv` (bez HTML a bez modelu):

- **`CREATE` (Def A, unverified):** **4** (`MS-2026-120001`, `120006`, `120007`, `120008`)
- **`CREATE` (Def B, verified):** **6** (`MS-2026-120101`, `120112`, `120114`, `120116`, `120118`, `120123`)
- **`CREATE` (Def B, unverified):** **4** (`MS-2026-120110`, `120111`, `120113`, `120115`)
- **`NEEDS_REVIEW`:** **3** (`orderId 63e494e9`, `MS-2026-120005`, `120122`)
- **`SKIP`:** **15** (`120002`, `120003`, `120004`, `120102`, `120103`, `120104`, `120105`, `120106`, `120107`, `120108`, `120109`, `120117`, `120120`, `120124`, `120125`)
- **Deduplikovaný riadok:** **1** (presný duplikát riadku #21 pre `MS-2026-120101`)

`32 unikátnych rozhodnutí + 1 deduplikovaný riadok = 33 vstupných riadkov.`

Pri behu nad uloženou hlavnou cache (`google/gemini-decision-2`, doslovný prompt `v1`, prah `0,90`) sa `python -m claims run` zhoduje s `labels.csv` na **0 rozdielov** (`4` CREATE Def A unverified, `6` CREATE Def B verified, `4` CREATE Def B unverified, `3` `NEEDS_REVIEW`, `15` `SKIP`).

### Súhrn evaluácie čítačky trackingu ([docs/eval-results.md](docs/eval-results.md))

| Model (`v1`) | Presnosť | Zmeškané reklamácie (`@0,90`) | Separácia skip | Separácia auto-open | Overené `IN_TRANSIT` (eval) | Priem. latencia | Cena (20 str. / 1 500/mes.) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `google/gemini-decision-2` *(hlavný)* | **20/20** | **0** | **9/9** (strop `0,2625`) | **9/9** (strop `0,0127`) | **9/9** | 251,8 ms | $0,0010 / **$0,0762** |
| `nace-ai/drex-max-v2` | **20/20** | **0** | **9/9** (strop `0,3561`) | **9/9** (strop `0,0067`) | 7/9 | 400,8 ms | $0,0006 / $0,0479 |
| `NVIDIA-Nemotron-3.5-Decision-8B-MLX-8bit` *(lokálny)* | 15/20 | 2 | 7/9 (strop `0,9619`) | 7/9 (strop `0,0675`) | 1/9 | 2522,3 ms | $0 (lokálne) |

Hlavné zistenia:

- **Pre Doručto SVG netreba screenshoty:** oba silnejšie textové rozhodovacie modely správne prečítali všetky 4 inline `<svg>` časové osi (spárovali `<circle fill="#00a86b">` so susedným `<text>`) a zachytili aj pascu s odovzdaním susedovi (`KV2026100115`) čisto s doslovným promptom `v1`. Lokálny 8B model (`15/20`, `0/6` overených Def B objednávok v `orders.json`) bol na toto v jednom priechode jednoducho malý, no potvrdil, že `TrackingClassifier` sa dá kedykoľvek vymeniť.
- **Čistá separácia a funkčný prah `0,90`:** pri Gemini má najrizikovejšia reklamovateľná stránka (`KV2026100115`) skóre `P(skip) = 0,2625`, kým každá preskočiteľná stránka má `≥ 0,9147`. Všetkých `9/9` `IN_TRANSIT` eval stránok má istotu `≥ 0,9603` (v `orders.json` to zodpovedá všetkým **6/6** overeným Def B reklamáciám).
- **Prečo ostal doslovný prompt `v1` namiesto `v2`:** testovali sme aj `v2` s doplnenou vetou o osobnom prevzatí príjemcom. Lokálnemu 8B modelu to pomohlo na `KV2026100115`, no na oboch silnejších modeloch to pokazilo `DT9100124` (`DELIVERED → UNKNOWN`), pretože Doručto v SVG uvádza len „Doručeno“ bez mena preberajúceho. `v2` sme preto zahodili a ostali pri doslovnom `v1` bez úniku z testovacích dát.
- **Kalibrácia, limity a produkčné DPA:** `KV2026100115` bola najmenej istá predikcia pri oboch silných modeloch (`0,7248` Gemini, `0,6372` Drex), čo potvrdzuje potrebu kalibrácie po dopravcoch počas `dry_run`. Výsledok `20/20` na `n = 20` je sľubná diagnostika, nie štatistický dôkaz. Evaluačné volania šli cez OpenRouter → Google AI Studio (~$0,08 mesačne pri 50 stránkach denne); produkcia vyžaduje priamu zmluvu s EU data residency a ZDR (viď `docs/design.pdf`).

## Prečo Python namiesto TypeScriptu

Pri časovom rámci 4–5 hodín dal Python + `uv` najčistejší a najrýchlejší stack na prácu s YAML pravidlami (`pyyaml`), čistením HTML5 (`beautifulsoup4`), kalendárnymi dňami v `ZoneInfo("Europe/Prague")`, evaluáciou a `pytest`. Čítačka trackingu sedí za minimálnym protokolom `TrackingClassifier`, takže model alebo runtime možno vymeniť bez zásahu do pravidiel.

## Nejasnosti, predpoklady a zámerné zjednodušenia

- **Neaktuálny stav v Mailshipe (`tracking_delivered`):** Objednávky `MS-2026-120105` (`KV2026100105`), `MS-2026-120117` (`EX7710117`) a `MS-2026-120124` (`DT9100124`) sú v `orders.json` stále v stave `carrier_picked_up`, hoci dopravca potvrdzuje `DELIVERED`. Engine ich preskočí (`tracking_delivered`) a do stavov v Mailshipe nezasahuje.
- **Def A + `IN_TRANSIT`:** Smeruje do `NEEDS_REVIEW` (`stale_status_picked_up`), nie do `SKIP`, aby zásielka prevzatá dopravcom neostala navždy neviditeľná pre Definíciu B.
- **Existujúce reklamácie:** Doslovné pravidlo zo zadania — akýkoľvek záznam v `complaints.json` (`draft`/`open`/`closed`) objednávku preskočí; prípad uzavretej reklamácie z iného dôvodu otvárame v `docs/questions.md`.
- **Prah istoty `0,90`:** Odvodený z pomeru ceny chýb (`P(DELIVERED) + P(RETURNING) ≥ C_miss / (C_miss + C_draft)`, cca `0,91` pri 10:1), nie naladený na `n = 20`. Natívne skóre modelu nie sú kalibrované; kalibrácia proti rozhodnutiam tímu patrí do `dry_run` týždňov.
- **Transparentnosť k evaluácii:** Pred napísaním `v1` som si prezrel všetkých 20 HTML stránok; prompt `v1` napriek tomu používa výhradne štyri doslovné definície z `data/README.md` bez príkladov z `labels.csv`.
- **Prehrávanie dát zo zadania a prísne loadery:** `claims run` zámerne používa fixný čas behu zo zadania (`2026-11-02 07:30 Europe/Prague`) a loadery pri chybe schémy zámerne padajú nahlas.

## Čo je zámerne vynechané

- **Renderovanie screenshotov (napr. Doručto SVG):** inline `<svg>` ostáva v čistom HTML a oba silnejšie textové modely (`google/gemini-decision-2`, `nace-ai/drex-max-v2`) dali na Doručto 4/4 bez renderovania.
- **Vybavovanie reklamácie po jej založení** (e-maily, komunikácia s dopravcom, zmena stavu objednávky v Mailshipe).
- **Ladenie 2-dňových a 14-dňových okien.**
- **Headless prehliadač** pre čisto JS tracking stránky (také stránky momentálne bezpečne padajú do `UNKNOWN`).
