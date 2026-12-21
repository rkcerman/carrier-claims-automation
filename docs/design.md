# Automatizácia denných reklamácií u dopravcov

## 1. Pravidlá vs. AI model

Proces beží raz denne o **07:30 (`Europe/Prague`)** a končí striktne založením reklamácie v Mailshipe. Následná komunikácia ostáva na ľuďoch. Riešenie delíme na dve vrstvy, aby pevné pravidlá ostali predvídateľné a AI riešila len neštruktúrovaný vstup:

| Vrstva | Čo rieši | Prečo takto |
| --- | --- | --- |
| **Klasický kód (Python)** | Celú pevnú biznis logiku: kontrolu lehôt (2 / 14 kalendárnych dní), blokujúce záznamy (vylúčené dopravy, existujúce reklamácie a vrátenia), priradenie reportéra a režim nasadenia. | Stopercentne predvídateľné, lacné a ľahko testovateľné. Pevnú biznis podmienku nemá zmysel odhadovať modelom. |
| **Rozhodovací AI model** *(odporúčame Gemini Decision 2)* | Jediná úloha: z vyčistenej trackingovej stránky dopravcu vybrať jeden zo 4 stavov (`DELIVERED`, `IN_TRANSIT`, `RETURNING`, `UNKNOWN`) spolu s mierou istoty pre každú možnosť. | Dopravcovia majú rôzne šablóny aj grafiku a stránky sa časom menia. Rozhodovací model nehalucinuje voľný text, vracia priame skóre istoty pre bezpečnostnú bránu a stojí ~$0,08 mesačne. |

## 2. Overenie doručenia u dopravcu

Väčšina kandidátov na reklamáciu vzniká preto, že synchronizácia stavov v Mailshipe mešká za realitou dopravcu (v dodaných dátach napr. MS-2026-120105, 120117 a 120124 stále svietia ako `carrier_picked_up`, hoci dopravca už potvrdil doručenie). V produkcii stav overujeme v dvoch krokoch:

1. **Mailship `retrack` API (prvá voľba):** autoritatívny, štruktúrovaný a lacný zdroj všade tam, kde ho dopravca podporuje.
2. **Univerzálna HTML čítačka (záloha):** odstráni balast stránky (menu, pätičku, skripty a pod.) a ponechá iba hlavný obsah vrátane vloženého `<svg>` (potrebné pre grafické časové osi ako u Doručto). Príliš veľké či nečitateľné stránky sa neskracujú naslepo. Bezpečne spadnú do neovereného konceptu, aby jedna zlá stránka nezastavila celú rannú dávku. Stránky vyžadujúce JavaScript rovnako skončia ako `UNKNOWN`. V produkcii sa najprv priamo volá dátový endpoint, z ktorého si stránka načítava stav, headless prehliadač až ako posledná možnosť.

**Rozhodovacia matica po overení (Definícia A vs. Definícia B):**

| Výsledný stav z trackingu | Definícia A (`waiting_for_carrier`, 2 dni) | Definícia B (`carrier_picked_up`, 14 dní) |
| --- | --- | --- |
| `DELIVERED` | `SKIP` (tracking_delivered) | `SKIP` (tracking_delivered) |
| `RETURNING` | `SKIP` (tracking_returning) | `SKIP` (tracking_returning) |
| `IN_TRANSIT` | `NEEDS_REVIEW` (stale_status_picked_up)* | `CREATE` (`VERIFIED` ak p ≥ 0,90, inak `UNVERIFIED`) |
| `UNKNOWN` alebo nedostupné | `CREATE` (`UNVERIFIED`, iba `draft`) | `CREATE` (`UNVERIFIED`, iba `draft`) |

*\* Zásielku, ktorú už dopravca prevzal a v Mailshipe stále svieti ako `waiting_for_carrier`, nemôžeme každý deň len preskakovať. Ostala by navždy mimo Definície B. Zaradením do `NEEDS_REVIEW` si ju všimne operátor a opraví stav. Reklamácie Definície A ostávajú vždy v stave `draft` aj po zapnutí režimu `auto`.*

## 3. Náklady chýb, výpadky a GDPR

- **Asymetrická cena chyby a prah 90 %:** Zmeškať oprávnenú reklamáciu stojí oveľa viac než založiť jeden zbytočný koncept (`draft`), ktorý pracovník za pár sekúnd zamietne. Systém preto objednávku preskočí len vtedy, keď si je doručením alebo návratom istý aspoň na 90 % (odvodené z pomeru nákladov ~10:1, nie naladené na 20 stránkach). Rovnakú 90 % hranicu vyžaduje aj automatické otvorenie straty; neplatné skóre zlyhá bezpečne do `UNKNOWN`.
- **Kalibrácia pred spustením:** Skóre istoty prichádza priamo z výstupu modelu (nejde o textový odhad), no na reálnych stránkach dopravcov ho ešte treba **nakalibrovať**. Aj Gemini Decision 2 mal najnižšiu istotu 0,72 pri odovzdaní susedovi (KV2026100115). Prahy preto overíme a doladíme po dopravcoch počas fázy `dry_run`.
- **Dočasný výpadok vs. chýbajúci tracking:** Pri prechodnej chybe dopravcu alebo API objednávku odložíme na ďalší deň (`SKIP`, výpadok > 2 dni spúšťa alert). Chýbajúce číslo zásielky (120111) či neexistujúca stránka (120110) naopak znamenajú nedostupné overenie a vznikne `UNVERIFIED` koncept. Chyba autorizácie, schémy či chýbajúca cache zastaví celý beh.
- **Hlavné riziko režimu `auto`:** Hrubý stav `IN_TRANSIT` zahŕňa aj zásielky, ktoré nemusia byť stratené — MS-2026-120116 (čaká v boxe do 4. 11.), MS-2026-120123 (na rozvoze) a MS-2026-120118 (neúspešný pokus, uložená na depe bez dátumu) mali na Gemini Decision 2 istotu ≥ 0,96. **Režim `auto` sa preto nezapína, kým reklamačné oddelenie nerozhodne postup pre balíky v boxe, na rozvoze a po neúspešnom pokuse.**
- **GDPR a zabezpečenie:** model musí bežať v EÚ bez uchovávania dát (ZDR), bot smie iba vytvárať reklamácie a tesne pred zápisom ešte raz overí, že reklamácia medzičasom nevznikla.

## 4. Bezpečné nasadenie, odovzdanie človeku a metriky

Postupné spúšťanie riadi jediný globálny prepínač režimu:

1. **Týždne 1–2 (`dry_run`):** systém iba loguje rozhodnutia bez zápisu do Mailshipu; porovnávame ich s prácou tímu a kalibrujeme prahy po dopravcoch.
2. **Týždne 3–4 (`draft`):** oprávnené reklamácie vznikajú ako koncepty (`draft`) na kontrolu človekom; sledujeme mieru úprav a zamietnutí. Keďže existujúci koncept blokuje ďalšie vyhodnotenie, ranný prehľad vypisuje aj robotom založené koncepty staršie ako 3 dni.
3. **Od 5. týždňa (`auto` — po vyjasnení výnimiek vyššie):** ako `open` sa otvárajú **iba** overené (`VERIFIED`) reklamácie Def B; neoverené prípady aj celá Def A ostávajú v `draft`. Dovtedy systém beží v `draft`.

**Kde preberá človek:** Tím nedostáva žiadny nový dashboard. Koncepty (`CREATE`) vznikajú priamo v Mailshipe s krátkou poznámkou a odkazom na sledovaciu stránku, takže ich pracovník za pár sekúnd potvrdí alebo zmaže. Prípady `NEEDS_REVIEW` a staré koncepty prídu hneď po dobehnutí úlohy v jednej krátkej rannej správe zoradenej podľa akcie (napr. cez Teams, s akciami ako *doplniť reportéra* či *skontrolovať starý koncept*).

**Produkčné KPI:** sledujeme kvalitu (falošné reklamácie, náhodné kontroly zmeškaných zo `SKIP`, podiel `UNKNOWN`), pomer `retrack` API vs. HTML záloha a prevádzkové náklady (~**$0,08 mesačne** pri 1 500 stránkach).

## 5. Voliteľné rozšírenia po nasadení

- **Detekcia zmeny tracking stránok:** pre každého dopravcu by sme ukladali štrukturálny odtlačok vyčisteného HTML (značky a triedy bez textu). Nový odtlačok spolu s poklesom istoty modelu alebo nárastom `UNKNOWN` by spustil upozornenie a opätovnú evaluáciu na novej vzorke stránok daného dopravcu. Model zmenu prežije, no tím sa o nej dozvie.

*Otvorené otázky pre reklamačné oddelenie a vývojárov Mailshipu (9 otázok) sú spísané v `README.md` a `docs/questions.md`.*
