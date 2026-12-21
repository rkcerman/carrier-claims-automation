# Otvorené otázky pred produkciou

## Pre reklamačné oddelenie

1. **Úložná doba v boxe, rozvoz a neúspešný pokus:** Majú objednávky v stave `carrier_picked_up`, ktoré ešte čakajú v úložnej dobe výdajného boxu (`MS-2026-120116`, do 4. 11.), sú na rozvoze (`MS-2026-120123`) alebo čakajú na depe po neúspešnom pokuse na stránke bez dátumu (`MS-2026-120118`), zakladať 14-dňovú reklamáciu straty automaticky, alebo počkať na uplynutie úložnej doby / výsledok opakovaného doručenia?
2. **Noví klienti bez reportéra:** Aký je náhradný postup pre klienta, ktorý nemá záznam v matici `reporters.csv` ani žiadnu históriu reklamácií (`Nový klient Zeta`: `MS-2026-120005`, `MS-2026-120122`)?
3. **Vedľajšie efekty `draft` vs. `open`:** Spúšťa založenie konceptu (`draft`) alebo otvorenej reklamácie (`open`) v Mailshipe automatické e-maily či notifikácie klientovi, reportérovi alebo dopravcovi?
4. **Uzavretá reklamácia z iného dôvodu:** Zadanie preskočí každú objednávku so záznamom v `complaints.json` (tak je to aj implementované). Má **uzavretá** reklamácia z *iného* dôvodu (napr. uzavreté nevyzdvihnutie alebo poškodenie) blokovať neskoršiu reklamáciu straty na tej istej objednávke?
5. **Workflow pre `UNKNOWN` / neoverených kandidátov:** Pri prípadoch ako `KV2026100115` (prevzal sused), `EX7710113` (nenájdené u dopravcu) či `MS-2026-120111` (chýbajúce tracking číslo) preferuje tím predpripravené `draft` reklamácie, alebo samostatnú frontu na kontrolu?

## Pre vývojárov Mailshipu

1. **Sémantika `retrack` API:** Beží `retrack` synchrónne alebo asynchrónne? Aké má rate limity a možnosti dávkovania a aktualizuje stav objednávky ešte pred opätovným načítaním?
2. **Nemenné `clientId`:** Poskytuje Mailship stabilné `clientId`, aby dohľadávanie reportéra nezáviselo od meniteľného názvu klienta?
3. **Príčina anomálií v exportoch:** Prečo chodia záznamy s `orderNumber: null` (`orderId 63e494e9`), prázdnym dopravcom/URL (`MS-2026-120110`) a presnými duplikátmi riadkov (`MS-2026-120101` riadky #9 a #21)?
4. **GDPR / DPA obmedzenia:** Ktoré externé AI API a regióny sú schválené pod firemným DPA (EU data residency + Zero Data Retention) na spracovanie trackingových stránok dopravcov?
