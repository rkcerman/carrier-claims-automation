# Výsledky evaluácie čítačky trackingu

- **Model:** `google/gemini-decision-2`
- **Verzia promptu:** `v1` (doslovné definície z `data/README.md`, žiadne príklady z `labels.csv`)
- **Zdroj pravdepodobností:** `native`
- **Prah istoty (pravidlá Def B):** `0.90` *(odvodený z pomeru nákladov chýb, nie naladený na `n = 20`; viď Separácia skóre)*
- **Surová presnosť:** **20 / 20** (100.0 %)

> **Transparentnosť k evaluácii:** Pred napísaním `v1` som si prezrel všetkých 20 trackingových stránok; `v1` napriek tomu používa výhradne štyri doslovné definície stavov z `data/README.md`.

## Výsledky po stránkach

`pravdepodobnosť` = skóre víťaznej triedy; `P(skip)` = P(DELIVERED) + P(RETURNING), skóre pre bránu preskočenia.

| súbor | dopravca | očakávaný | predikovaný | pravdepodobnosť | P(skip) | ✓/✗ | latencia (ms) | cena (USD) |
| --- | --- | --- | --- | ---: | ---: | :---: | ---: | ---: |
| `KV2026100101.html` | Kurýr Vltava | `IN_TRANSIT` | `IN_TRANSIT` | 0.9754 | 0.0064 | ✓ | 335.7 | 0.000053 |
| `KV2026100105.html` | Kurýr Vltava | `DELIVERED` | `DELIVERED` | 0.9917 | 0.9927 | ✓ | 232.1 | 0.000053 |
| `KV2026100115.html` | Kurýr Vltava | `UNKNOWN` | `UNKNOWN` | 0.7248 | 0.2625 | ✓ | 273.4 | 0.000055 |
| `KV2026100118.html` | Kurýr Vltava | `IN_TRANSIT` | `IN_TRANSIT` | 0.9797 | 0.0082 | ✓ | 254.2 | 0.000054 |
| `KV2026100123.html` | Kurýr Vltava | `IN_TRANSIT` | `IN_TRANSIT` | 0.9603 | 0.0085 | ✓ | 170.0 | 0.000054 |
| `KV2026100190.html` | Kurýr Vltava | `RETURNING` | `RETURNING` | 0.9878 | 0.9903 | ✓ | 169.2 | 0.000053 |
| `PN55100116.html` | ParcelNord | `IN_TRANSIT` | `IN_TRANSIT` | 0.9883 | 0.0050 | ✓ | 236.8 | 0.000048 |
| `PN55100114.html` | ParcelNord | `IN_TRANSIT` | `IN_TRANSIT` | 0.9864 | 0.0050 | ✓ | 334.6 | 0.000041 |
| `PN55100191.html` | ParcelNord | `DELIVERED` | `DELIVERED` | 0.9950 | 0.9958 | ✓ | 150.9 | 0.000048 |
| `PN55100192.html` | ParcelNord | `RETURNING` | `RETURNING` | 0.9940 | 0.9958 | ✓ | 371.9 | 0.000049 |
| `PN55100193.html` | ParcelNord | `DELIVERED` | `DELIVERED` | 0.9946 | 0.9953 | ✓ | 400.6 | 0.000046 |
| `EX7710113.html` | Expedo | `UNKNOWN` | `UNKNOWN` | 0.9917 | 0.0046 | ✓ | 419.8 | 0.000042 |
| `EX7710117.html` | Expedo | `DELIVERED` | `DELIVERED` | 0.9946 | 0.9953 | ✓ | 232.6 | 0.000042 |
| `EX7710194.html` | Expedo | `IN_TRANSIT` | `IN_TRANSIT` | 0.9890 | 0.0041 | ✓ | 154.3 | 0.000042 |
| `EX7710195.html` | Expedo | `RETURNING` | `RETURNING` | 0.9933 | 0.9949 | ✓ | 213.8 | 0.000043 |
| `EX7710196.html` | Expedo | `IN_TRANSIT` | `IN_TRANSIT` | 0.9869 | 0.0048 | ✓ | 356.4 | 0.000041 |
| `DT9100112.html` | Doručto | `IN_TRANSIT` | `IN_TRANSIT` | 0.9802 | 0.0059 | ✓ | 210.1 | 0.000063 |
| `DT9100124.html` | Doručto | `DELIVERED` | `DELIVERED` | 0.9123 | 0.9147 | ✓ | 161.3 | 0.000063 |
| `DT9100197.html` | Doručto | `IN_TRANSIT` | `IN_TRANSIT` | 0.9808 | 0.0060 | ✓ | 163.5 | 0.000063 |
| `DT9100198.html` | Doručto | `RETURNING` | `RETURNING` | 0.9909 | 0.9935 | ✓ | 195.6 | 0.000063 |

## Surová 4×4 matica zámen a zníženia po prahovej bráne (Def B)

Riadky = očakávaný stav (`labels.csv`), stĺpce = surová predikcia modelu. Posledný stĺpec zobrazuje zníženia do `UNKNOWN` po bráne pri prahu `0.90`.

| očakávaný \ predikovaný | DELIVERED | IN_TRANSIT | RETURNING | UNKNOWN | zníženia po bráne |
| --- | ---: | ---: | ---: | ---: | ---: |
| `DELIVERED` | 5 | 0 | 0 | 0 | 0 |
| `IN_TRANSIT` | 0 | 9 | 0 | 0 | 0 |
| `RETURNING` | 0 | 0 | 4 | 0 | 0 |
| `UNKNOWN` | 0 | 0 | 0 | 2 | 0 |

## Chyby podľa prevádzkového dopadu

- **Drahé potlačenia** (isté `DELIVERED`/`RETURNING` pri `IN_TRANSIT`/`UNKNOWN` → zmeškaná reklamácia): **0**
- **Falošné automatické otvorenia** (isté nesprávne `IN_TRANSIT` → overené → `open` v režime `auto`): **0**
- **Lacné / bezdopadové** (`UNKNOWN` navyše → neškodný koncept, zámena `DELIVERED`↔`RETURNING` → obe preskočia, alebo zníženie pri nízkej istote): **0**

## Separácia skóre (bez prahu)

Pre každé rozhodnutie brány: najvyššie skórujúca stránka, ktorá *nesmie* prejsť, a koľko stránok, ktoré prejsť majú, skóruje nad ňou. Ak všetky prechádzajúce stránky skórujú vyššie, existuje prah s nulou chýb; inak žiaden prah model nezachráni, pomôže len lepší model alebo vstup. Na `n = 20` ide o diagnostiku, nie o kalibráciu.

| rozhodnutie | skóre | najvyššia stránka, ktorá nesmie prejsť | jej skóre | správne stránky nad ňou |
| --- | --- | --- | ---: | ---: |
| preskočiť reklamáciu | `P(DELIVERED)+P(RETURNING)` | `KV2026100115.html` (`UNKNOWN`) | 0.2625 | 9 / 9 |
| auto-otvorenie (Def B) | `P(IN_TRANSIT)` | `KV2026100115.html` (`UNKNOWN`) | 0.0127 | 9 / 9 |

## Citlivosť prahu istoty (Def B)

Vyhodnotené striktne podľa **pravidiel Def B** (20 stránok nenesie príznak A/B; Def A nemá testovacie stránky). Prah vychádza z pomeru ceny chýb, nie z tejto tabuľky: preskočiť iba pri `P(skip) ≥ C_miss / (C_miss + C_draft)` (cca `0,91`, ak zmeškaná reklamácia stojí cca 10× viac než zbytočný koncept). Automatické otvorenie má vlastný pomer nákladov (`C_false_open / (C_false_open + C_draft)`); spoločný predvolený prah `0,90` drží konfiguráciu jednoduchú. Kalibrácia skóre po dopravcoch proti rozhodnutiam tímu počas `dry_run` predchádza akémukoľvek spoliehaniu sa na prah.

| prah | správne (surové) | zhoda po bráne | drahé potlačenia | falošné auto-open | zníženia | overené `IN_TRANSIT` |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.50 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.70 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.85 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.90 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.95 | 20 | 19 | 0 | 0 | 1 | 9 |

## Latencia a cena

- **Priemerná latencia:** 251.8 ms
- **Mediánová latencia:** 232.3 ms
- **Celková cena evaluácie (20 stránok):** $0.001016
- **Priemerná cena za stránku:** $0.000051
- **Odhadovaná mesačná cena API (50/deň × 30 dní = 1500 stránok):** $0.0762

*Skutočne účtovaná cena API z tohto evaluačného behu (OpenRouter → Google AI Studio); produkcia vyžaduje priamu zmluvu s EU data residency a ZDR (viď `docs/design.md`).*

## Porovnanie modelov (`v1`)

Všetky modely vyhodnotené offline na rovnakom doslovnom prompte `v1` a pri prahu `0.90`.

| model | surová presnosť | zmeškané reklamácie | separácia skip (strop) | separácia auto-open (strop) | overené `IN_TRANSIT` | priem. latencia | cena (20 str. / 1 500/mes.) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `google/gemini-decision-2` | 20/20 | 0 | 9/9 (0.2625) | 9/9 (0.0127) | 9/9 | 251.8 ms | $0.0010 / $0.0762 |
| `nace-ai/drex-max-v2` | 20/20 | 0 | 9/9 (0.3561) | 9/9 (0.0067) | 7/9 | 400.8 ms | $0.0006 / $0.0479 |
| `NVIDIA-Nemotron-3.5-Decision-8B-MLX-8bit` | 15/20 | 2 | 7/9 (0.9619) | 7/9 (0.0675) | 1/9 | 2522.3 ms | $0 (lokálne) |
