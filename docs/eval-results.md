# Tracking Reader Evaluation Results

- **Model:** `google/gemini-decision-2`
- **Prompt version:** `v1` (verbatim definitions from `data/README.md`, zero leaked examples from `labels.csv`)
- **Probability source:** `native`
- **Confidence gate threshold (Def B rules):** `0.90` *(set from an assumed error-cost ratio, not tuned on `n = 20`; see Score Separation)*
- **Raw accuracy:** **20 / 20** (100.0%)

> **Honest evaluation disclosure:** I had inspected all 20 tracking pages before writing `v1`; `v1` uses only the four state definitions from `data/README.md` word for word.

## Per-Page Results

`probability` = top-class score; `P(skip)` = P(DELIVERED)+P(RETURNING), the score the skip gate uses.

| file | carrier | expected | predicted | probability | P(skip) | ✓/✗ | latency_ms | cost_usd |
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

## Raw 4×4 Confusion Matrix & Post-Gate Downgrades (Def B)

Rows = expected label (`labels.csv`), Columns = raw model prediction. Rightmost column shows post-gate downgrades at threshold `0.90`.

| expected \ predicted | DELIVERED | IN_TRANSIT | RETURNING | UNKNOWN | post-gate downgrades |
| --- | ---: | ---: | ---: | ---: | ---: |
| `DELIVERED` | 5 | 0 | 0 | 0 | 0 |
| `IN_TRANSIT` | 0 | 9 | 0 | 0 | 0 |
| `RETURNING` | 0 | 0 | 4 | 0 | 0 |
| `UNKNOWN` | 0 | 0 | 0 | 2 | 0 |

## Errors Grouped by Operational Impact

- **Expensive suppressions** (confident `DELIVERED`/`RETURNING` on `IN_TRANSIT`/`UNKNOWN` → missed claim): **0**
- **False auto-opens** (confident wrong `IN_TRANSIT` → verified → `open` in `auto` mode): **0**
- **Cheap / zero-cost** (extra `UNKNOWN` → harmless draft, `DELIVERED`↔`RETURNING` swap → both skip, or low-confidence downgrade): **0**

## Score Separation (threshold-free)

For each gate decision: the highest-scoring page that must *not* pass, and how many pages that should pass score above it. If every should-pass page scores above it, some cut-off acts on all of them with zero errors; if not, no threshold can fix the model, only a better model or input can. On `n = 20` this is a diagnostic, not a calibration.

| decision | score | highest page that must not pass | its score | should-pass pages above it |
| --- | --- | --- | ---: | ---: |
| skip claim | `P(DELIVERED)+P(RETURNING)` | `KV2026100115.html` (`UNKNOWN`) | 0.2625 | 9 / 9 |
| auto-open (Def B) | `P(IN_TRANSIT)` | `KV2026100115.html` (`UNKNOWN`) | 0.0127 | 9 / 9 |

## Def B Confidence-Threshold Sweep

Evaluated strictly under **Def B rules** (the 20 pages carry no A/B definition; Def A has no fixture pages). The threshold comes from error costs, not from this sweep: skip only when `P(skip) ≥ C_miss / (C_miss + C_draft)` (≈ `0.91` if a missed claim costs ~10× an unneeded draft). The auto-open decision has its own cost ratio (`C_false_open / (C_false_open + C_draft)`); one shared `0.90` default keeps it simple. Calibrating the scores per carrier against clerk decisions during the `dry_run` weeks comes before trusting any cut-off.

| threshold | raw_correct | effective_match | expensive_suppressions | false_auto_opens | downgrades | verified_IN_TRANSIT_true |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.50 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.70 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.85 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.90 | 20 | 20 | 0 | 0 | 0 | 9 |
| 0.95 | 20 | 19 | 0 | 0 | 1 | 9 |

## Latency & Cost

- **Mean latency:** 251.8 ms
- **Median latency:** 232.3 ms
- **Total eval cost (20 pages):** $0.001016
- **Mean cost per page:** $0.000051
- **Projected monthly API cost for this model (50/day × 30 days = 1500 pages):** $0.0762

*Billed per-call API cost from this evaluation run (OpenRouter → Google AI Studio); production requires a direct EU-residency + ZDR contract (see `docs/design.md`).*

## Model Comparison (`v1`)

All models evaluated offline against the same verbatim `v1` prompt and `threshold = 0.90`.

| model | raw | missed claims | skip separation (ceil) | auto-open separation (ceil) | verified `IN_TRANSIT` | mean latency | cost (20p / 1500/mo) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `google/gemini-decision-2` | 20/20 | 0 | 9/9 (0.2625) | 9/9 (0.0127) | 9/9 | 251.8 ms | $0.0010 / $0.0762 |
| `nace-ai/drex-max-v2` | 20/20 | 0 | 9/9 (0.3561) | 9/9 (0.0067) | 7/9 | 400.8 ms | $0.0006 / $0.0479 |
| `NVIDIA-Nemotron-3.5-Decision-8B-MLX-8bit` | 15/20 | 2 | 7/9 (0.9619) | 7/9 (0.0675) | 1/9 | 2522.3 ms | $0 (local) |
