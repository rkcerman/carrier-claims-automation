# Automatizácia denných reklamácií u dopravcov — Návrh riešenia

## 1. Pravidlá vs. model (prečo bez agentového frameworku)

Proces beží raz denne o **07:30 (`Europe/Prague`)** a končí striktne založením reklamácie v Mailshipe — celá následná komunikácia s dopravcom aj klientom ostáva na ľuďoch. Architektúra je prísne rozdelená na dve vrstvy:

- **Deterministický kód v Pythone (`rules.py`, `engine.py`):** rieši 100 % štruktúrovaných pravidiel — deduplikáciu (`orderNumber`, pri prázdnom čísle fallback na `orderId`, aby sa rôzne chybné riadky nezliali), kontrolu údajov, oprávnené stavy z `rules.yaml`, kalendárne dni v pražskom čase (`packedAt` pre Definíciu A, `shippedAt` pre Definíciu B, nikdy `updatedAt`), vylúčené spôsoby dopravy, kontrolu existujúcich reklamácií a WMS vratiek, dohľadanie reportéra (najprv matica v `reporters.csv`, až potom najnovší `createdAt` z histórie) a prepínač režimu nasadenia.
- **Jeden izolovaný klasifikátor (`classifier.py`):** má jedinú úlohu — z vyčisteného HTML sledovacej stránky dopravcu určiť stav `{DELIVERED, IN_TRANSIT, RETURNING, UNKNOWN}` spolu s natívnou pravdepodobnosťou pre každú triedu (zatiaľ nekalibrovanou na reálnu prevádzku; viď sekciu 3).

**Prečo nepoužiť LangGraph / CrewAI ani scrapery pre každého dopravcu?** Okrem čítania HTML ide o úplne presnú biznis logiku. Agentová slučka okolo pevných pravidiel len zhorší predvídateľnosť, zdvihne cenu, latenciu aj zložitosť auditu bez akéhokoľvek prínosu pre presnosť. Scrapery šité na mieru jednotlivým dopravcom zas zlyhajú pri prvej zmene šablóny alebo pridaní nového dopravcu. Univerzálne vyčistenie HTML5 v kombinácii so zameniteľným rozhraním `TrackingClassifier` funguje bez úprav naprieč dopravcami.

## 2. Overenie doručenia u dopravcu

Väčšina kandidátov na reklamáciu vzniká preto, že synchronizácia stavov v Mailshipe mešká za realitou dopravcu (v dodaných dátach napr. `MS-2026-120105`, `120117` a `120124` stále svietia ako `carrier_picked_up`, hoci dopravca už potvrdil doručenie). V produkcii preto stav overujeme v dvoch vrstvách:

1. **Mailship `retrack` API (prvá voľba):** autoritatívny, štruktúrovaný a lacný zdroj všade tam, kde ho dopravca podporuje.
2. **Univerzálna HTML čítačka (záloha):** odstráni balast (`script`, `style`, `noscript`, `header`, `footer`, `nav`, `aside`, `form`, `iframe`, `template`, komentáre a skryté prvky), no ponechá `<main>` vrátane vložených `<svg>` (potrebné pre grafické časové osi ako u dopravcu Doručto). Príliš veľké (> 256 KB surové alebo > 16 KB po vyčistení) či nečitateľné stránky sa neskracujú naslepo — pre danú objednávku sa bezpečne vyhodnotia ako nedostupné (`UNVERIFIED` koncept), aby jedna problematická stránka nezastavila celú rannú dávku. Stránky vyžadujúce JavaScript rovnako spadnú do `UNKNOWN` (ak sa objavia v produkcii, bude potrebný headless prehliadač).

**Rozhodovacia matica po overení (Definícia A vs. Definícia B):**

| Výsledný stav z trackingu | Definícia A (`waiting_for_carrier`, 2 dni) | Definícia B (`carrier_picked_up`, 14 dní) |
| --- | --- | --- |
| `DELIVERED` | `SKIP` (`tracking_delivered`) | `SKIP` (`tracking_delivered`) |
| `RETURNING` | `SKIP` (`tracking_returning`) | `SKIP` (`tracking_returning`) |
| `IN_TRANSIT` | `NEEDS_REVIEW` (`stale_status_picked_up`)* | `CREATE` (`VERIFIED` ak `p ≥ 0,90`, inak `UNVERIFIED`) |
| `UNKNOWN` alebo nedostupné | `CREATE` (`UNVERIFIED`, iba `draft`) | `CREATE` (`UNVERIFIED`, iba `draft`) |

*\* Zásielku, ktorú už dopravca prevzal, ale v Mailshipe stále svieti ako `waiting_for_carrier`, nemôžeme každý deň len preskakovať — navždy by ostala skrytá pred Definíciou B. Zaradením do `NEEDS_REVIEW` si ju všimne operátor a opraví stav. Reklamácie Definície A zároveň ostávajú vždy v stave `draft` aj po zapnutí režimu `auto`.*

## 3. Náklady chýb, výpadky a GDPR

- **Asymetrická cena chyby a prah istoty (`0,90`):** Zmeškať oprávnenú reklamáciu (falošné `DELIVERED`/`RETURNING`) je oveľa drahšie než založiť jeden zbytočný koncept (`draft`), ktorý pracovník za pár sekúnd zamietne. Keďže `DELIVERED` aj `RETURNING` vedú k rovnakému výsledku (`SKIP`), brána preskočí objednávku iba vtedy, keď platí **`P(DELIVERED) + P(RETURNING) ≥ prah`**. Prah nevychádza z 20 testovacích stránok, ale z pomeru nákladov chýb: preskočiť sa oplatí pri `P(skip) ≥ C_miss / (C_miss + C_draft)` (pri pomere ~10:1 je to ~`0,91`). Pri Definícii B sa zásielka v stave `IN_TRANSIT` označí ako `VERIFIED` (`open` v režime `auto`) len pri `P(IN_TRANSIT) ≥ 0,90` (samostatné rozhodnutie s vlastným pomerom nákladov `C_false_open / (C_false_open + C_draft)`; jednotných `0,90` drží konfiguráciu jednoduchú), inak vznikne len `draft`. Rovnakých `0,90` vyžaduje aj `IN_TRANSIT → NEEDS_REVIEW` pri Definícii A. Neplatné pravdepodobnosti (mimo `[0, 1]`, `NaN`, neznáme triedy, súčet > 1) alebo non-native skóre vždy zlyhajú bezpečne do `UNKNOWN`.
- **Kalibrácia v ostrej prevádzke:** Pravdepodobnosti z rozhodovacieho modelu sú natívne, ale na reálnych stránkach dopravcov ešte **nie sú kalibrované**. V našej evaluácii robil lokálny 8B model sebavedomé chyby na `0,96`; aj víťazný `google/gemini-decision-2` (`20/20` na `v1`) mal najnižšiu istotu pri odovzdaní susedovi (`KV2026100115`: `0,72`, `P(skip) = 0,26`). Predtým, než sa na akýkoľvek prah spoľahneme, treba skóre nakalibrovať po jednotlivých dopravcoch proti rozhodnutiam reklamačného tímu počas fázy `dry_run`.
- **Dočasný výpadok vs. chýbajúci tracking:** Pri prechodnej chybe dopravcu alebo API (timeout, HTTP 429, 5xx) objednávku odložíme na zajtra (`SKIP` / `verification_deferred`), aby sme tím nezaplavili konceptmi — jeden deň pri 14-dňovom okne neprekáža (výpadok > 2 dni spúšťa alert). Chýbajúce číslo zásielky (`120111`) alebo neexistujúca stránka (`120110`) naopak znamenajú, že overenie nie je k dispozícii, takže vznikne `UNVERIFIED` koncept. Chyba autorizácie, schémy odpovede alebo chýbajúci záznam v cache celý beh zastaví, aby sa na poškodených dátach nezakladali reklamácie.
- **Hlavné riziko režimu `auto`:** Hrubý stav `IN_TRANSIT` pokrýva aj zásielky, ktoré nie sú stratené — `MS-2026-120116` (čaká v boxe do 4. 11.) a `MS-2026-120123` (dnes na rozvoze) dosiahli na `google/gemini-decision-2` istotu `≥ 0,96` a v `auto` režime by sa otvorili ako reklamácie straty. **Režim `auto` sa preto nezapína, kým reklamačné oddelenie nerozhodne Q1** (postup pre výdajné miesta a zásielky na rozvoze). Všetky prípady `NEEDS_REVIEW` (`missing_order_number`, `missing_reporter`, `stale_status_picked_up`, `conflicting_duplicate`) končia v dennom prehľade pre tím.
- **GDPR a prevádzkové zabezpečenie:** Produkcia vyžaduje klasifikačné API s **EU data residency a Zero Data Retention (ZDR)** — pred nasadením konkrétneho modelu treba overiť DPA, prípadne ho vymeniť za rozhraním `TrackingClassifier`. Prípadná anonymizácia osobných údajov sa nesmie robiť krehkými regexmi, ktoré by vymazali dôležité slová typu *„soused“*. Zakladanie reklamácií beží pod tokenom s právom iba vytvárať záznamy (nikdy nemeniť stavy objednávok v Mailshipe) a idempotenciu poisťuje opätovná kontrola existujúcich reklamácií tesne pred zápisom.

## 4. Bezpečné nasadenie a metriky

Postupné spúšťanie riadi jediný globálny prepínač režimu:

1. **Týždne 1–2 (`dry_run`):** systém iba zapisuje rozhodnutia do logu (`target_claim_status = None`); porovnávame ich s manuálnymi rozhodnutiami tímu a kalibrujeme prahy po dopravcoch.
2. **Týždne 3–4 (`draft`):** všetky oprávnené reklamácie sa zakladajú ako koncepty (`draft`) na kontrolu človekom; meriame mieru úprav a zamietnutí.
3. **Od 5. týždňa (`auto` — podmienené odpoveďou na Q1):** po vyjasnení pravidiel pre výdajné miesta a zásielky na rozvoze sa ako `open` otvárajú **iba** overené (`VERIFIED`) reklamácie Definície B; neoverené reklamácie a celá Definícia A ostávajú v `draft`. Dovtedy systém beží v režime `draft`.

**Produkčné KPI:** miera falošných reklamácií (otvorené reklamácie na neskôr doručené či nestratené zásielky), vzorkovaná miera zmeškaných reklamácií (náhodné kontroly zo `SKIP`), pomer `retrack` API vs. HTML záloha, podiel `UNKNOWN` a denná cena/latencia (pri 50 kandidátoch denne = 1 500 stránok mesačne vychádza `google/gemini-decision-2` približne na **$0,08 mesačne**).
