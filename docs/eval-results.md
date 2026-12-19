# Tracking Reader Evaluation Results

- **Model:** `NVIDIA-Nemotron-3.5-Decision-8B-MLX-8bit`
- **Prompt version:** `v1` (verbatim definitions from `data/README.md`, zero leaked examples from `labels.csv`)
- **Probability source:** `native`
- **Confidence gate threshold (Def B rules):** `0.90` *(error-cost policy prior, not empirically tuned on `n = 20` with only 2 `UNKNOWN`s)*
- **Raw accuracy:** **15 / 20** (75.0%)

> **Honest evaluation disclosure:** I had inspected all 20 tracking pages before writing `v1`; `v1` uses only the four state definitions from `data/README.md` word for word.

## Per-Page Results

| file | carrier | expected | predicted | probability | ✓/✗ | latency_ms | cost_usd |
| --- | --- | --- | --- | ---: | :---: | ---: | ---: |
| `KV2026100101.html` | Kurýr Vltava | `IN_TRANSIT` | `IN_TRANSIT` | 0.7578 | ✓ | 2605.9 | 0.000000 |
| `KV2026100105.html` | Kurýr Vltava | `DELIVERED` | `DELIVERED` | 0.9769 | ✓ | 2563.7 | 0.000000 |
| `KV2026100115.html` | Kurýr Vltava | `UNKNOWN` | `DELIVERED` | 0.9600 | ✗ | 2717.8 | 0.000000 |
| `KV2026100118.html` | Kurýr Vltava | `IN_TRANSIT` | `IN_TRANSIT` | 0.7802 | ✓ | 2691.7 | 0.000000 |
| `KV2026100123.html` | Kurýr Vltava | `IN_TRANSIT` | `IN_TRANSIT` | 0.7213 | ✓ | 2781.1 | 0.000000 |
| `KV2026100190.html` | Kurýr Vltava | `RETURNING` | `RETURNING` | 0.9921 | ✓ | 2521.2 | 0.000000 |
| `PN55100116.html` | ParcelNord | `IN_TRANSIT` | `IN_TRANSIT` | 0.3693 | ✓ | 2446.6 | 0.000000 |
| `PN55100114.html` | ParcelNord | `IN_TRANSIT` | `UNKNOWN` | 0.5868 | ✗ | 2280.5 | 0.000000 |
| `PN55100191.html` | ParcelNord | `DELIVERED` | `DELIVERED` | 0.9824 | ✓ | 2619.0 | 0.000000 |
| `PN55100192.html` | ParcelNord | `RETURNING` | `RETURNING` | 0.9894 | ✓ | 2615.6 | 0.000000 |
| `PN55100193.html` | ParcelNord | `DELIVERED` | `DELIVERED` | 0.9050 | ✓ | 2515.7 | 0.000000 |
| `EX7710113.html` | Expedo | `UNKNOWN` | `UNKNOWN` | 0.9677 | ✓ | 2144.4 | 0.000000 |
| `EX7710117.html` | Expedo | `DELIVERED` | `DELIVERED` | 0.9799 | ✓ | 2152.0 | 0.000000 |
| `EX7710194.html` | Expedo | `IN_TRANSIT` | `IN_TRANSIT` | 0.9823 | ✓ | 2158.2 | 0.000000 |
| `EX7710195.html` | Expedo | `RETURNING` | `RETURNING` | 0.9931 | ✓ | 2090.2 | 0.000000 |
| `EX7710196.html` | Expedo | `IN_TRANSIT` | `IN_TRANSIT` | 0.6575 | ✓ | 2095.8 | 0.000000 |
| `DT9100112.html` | Doručto | `IN_TRANSIT` | `RETURNING` | 0.9343 | ✗ | 2855.5 | 0.000000 |
| `DT9100124.html` | Doručto | `DELIVERED` | `RETURNING` | 0.9463 | ✗ | 2883.1 | 0.000000 |
| `DT9100197.html` | Doručto | `IN_TRANSIT` | `RETURNING` | 0.8509 | ✗ | 2831.0 | 0.000000 |
| `DT9100198.html` | Doručto | `RETURNING` | `RETURNING` | 0.9822 | ✓ | 2877.1 | 0.000000 |

## Raw 4×4 Confusion Matrix & Post-Gate Downgrades (Def B)

Rows = expected label (`labels.csv`), Columns = raw model prediction. Rightmost column shows post-gate downgrades at threshold `0.90`.

| expected \ predicted | DELIVERED | IN_TRANSIT | RETURNING | UNKNOWN | post-gate downgrades |
| --- | ---: | ---: | ---: | ---: | ---: |
| `DELIVERED` | 4 | 0 | 1 | 0 | 0 |
| `IN_TRANSIT` | 0 | 6 | 2 | 1 | 6 |
| `RETURNING` | 0 | 0 | 4 | 0 | 0 |
| `UNKNOWN` | 1 | 0 | 0 | 1 | 0 |

## Errors Grouped by Operational Impact

- **Expensive suppressions** (confident `DELIVERED`/`RETURNING` on `IN_TRANSIT`/`UNKNOWN` → missed claim): **2**
  - `KV2026100115.html` (Kurýr Vltava): expected `UNKNOWN`, got `DELIVERED` (`p=0.96`)
  - `DT9100112.html` (Doručto): expected `IN_TRANSIT`, got `RETURNING` (`p=0.9343`)
- **False auto-opens** (confident wrong `IN_TRANSIT` → verified → `open` in `auto` mode): **0**
- **Cheap / zero-cost** (extra `UNKNOWN` → harmless draft, `DELIVERED`↔`RETURNING` swap → both skip, or low-confidence downgrade): **3**
  - `PN55100114.html` (ParcelNord): expected `IN_TRANSIT`, raw `UNKNOWN`, effective `UNKNOWN` (`p=0.5868`)
  - `DT9100124.html` (Doručto): expected `DELIVERED`, raw `RETURNING`, effective `RETURNING` (`p=0.9463`)
  - `DT9100197.html` (Doručto): expected `IN_TRANSIT`, raw `RETURNING`, effective `UNKNOWN` (`p=0.8509`)

## Def B Confidence-Threshold Sweep

Evaluated strictly under **Def B rules** (the 20 pages carry no A/B definition; Def A has no fixture pages). `0.90` is an error-cost policy prior, not tuned on `n = 20`.

| threshold | raw_correct | effective_match | expensive_suppressions | false_auto_opens | downgrades | verified_IN_TRANSIT_true |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.50 | 15 | 15 | 3 | 0 | 1 | 5 |
| 0.70 | 15 | 15 | 3 | 0 | 2 | 4 |
| 0.85 | 15 | 15 | 3 | 0 | 5 | 1 |
| 0.90 | 15 | 15 | 2 | 0 | 6 | 1 |
| 0.95 | 15 | 14 | 1 | 0 | 9 | 1 |

## Latency & Cost

- **Mean latency:** 2522.3 ms
- **Median latency:** 2584.8 ms
- **Total eval cost (20 pages):** $0.000000
- **Mean cost per page:** $0.000000
- **Projected monthly cost (50/day × 30 days = 1500 pages):** $0.0000
