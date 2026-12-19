# Daily Carrier Claim Automation — Design Document

## 1. Rules vs. Model (Why Not an Agent Framework)

A daily scheduled DAG runs at **07:30 `Europe/Prague`** and stops strictly at claim creation (all post-creation handling remains human). The pipeline splits strictly into two layers:

- **Deterministic Python engine (`rules.py`, `engine.py`):** 100% of structured checks — deduplication (`orderNumber`, falling back to `orderId` so blank-number rows never collide), data integrity, `rules.yaml` status eligibility, Prague calendar-day windows (`packedAt` for Def A, `shippedAt` for Def B, never `updatedAt`), excluded shipping methods, existing complaint and WMS return guards, reporter resolution (matrix before newest parsed `createdAt`), and rollout mode switching.
- **One isolated, stateless classifier (`classifier.py`):** Used solely to map unstructured carrier HTML to `{DELIVERED, IN_TRANSIT, RETURNING, UNKNOWN}` with native per-class probabilities (not yet calibrated on carrier pages; see §3).

**Why no LangGraph / CrewAI?** Everything except HTML reading is exact business logic. Putting an agent loop around deterministic rules adds non-determinism, latency, token cost, and harder auditing with zero accuracy upside. Per-carrier HTML scrapers were likewise rejected because any markup change or new carrier breaks brittle selectors; carrier-agnostic HTML5 cleanup plus a swappable single-function `TrackingClassifier` protocol generalizes across layouts.

## 2. Delivery Truth Cascade

Candidates arise primarily because Mailship sync lags behind carrier reality (e.g. `MS-2026-120105`, `120117`, and `120124` still show `carrier_picked_up` while carrier tracking confirms delivery). Production verifies delivery in two layers:

1. **Layer 1 — Mailship `retrack` API (primary):** Authoritative, structured, cheap, and avoids scraping whenever supported by the carrier.
2. **Layer 2 — Carrier-agnostic HTML reader (fallback):** Strips chrome (`script`, `style`, `noscript`, `header`, `footer`, `nav`, `aside`, `form`, `iframe`, `template`), comments, and hidden nodes while preserving `<main>` and inline `<svg>` subtrees (needed for SVG timelines such as Doručto). Oversized (> 256 KB raw or > 16 KB cleaned) or unreadable pages fail closed to `UNVERIFIED` drafts rather than being silently truncated or crashing the batch; pure JS-rendered pages likewise return `UNKNOWN` and would require headless rendering if encountered in production.

**Post-verification matrix (Definition A vs. B):**

| Effective tracking state | Def A (`waiting_for_carrier`, 2d) | Def B (`carrier_picked_up`, 14d) |
| --- | --- | --- |
| `DELIVERED` | `SKIP` (`tracking_delivered`) | `SKIP` (`tracking_delivered`) |
| `RETURNING` | `SKIP` (`tracking_returning`) | `SKIP` (`tracking_returning`) |
| `IN_TRANSIT` | `NEEDS_REVIEW` (`stale_status_picked_up`)* | `CREATE` (`VERIFIED` if `p ≥ 0.90`, else `UNVERIFIED`) |
| `UNKNOWN` or unavailable | `CREATE` (`UNVERIFIED`, `draft` only) | `CREATE` (`UNVERIFIED`, `draft` only) |

\* A carrier-picked-up parcel still marked `waiting_for_carrier` cannot be skipped daily or it would stay hidden from Def B forever; routing it to a clerk fixes the stale status. Def A claims always stay `draft`-only even in `auto` mode.

## 3. Error Cost, Outages & GDPR

- **Asymmetric error cost & confidence gate (`0.90`):** Suppressing a genuine claim (false `DELIVERED`/`RETURNING`) is far costlier than creating an extra `draft`. Since `DELIVERED` and `RETURNING` lead to the same action, the gate skips a claim only when **`P(DELIVERED) + P(RETURNING) ≥ threshold`**, checked before anything else. The threshold follows from error costs, not from the 20 fixture pages: skip iff `P(skip) ≥ C_miss / (C_miss + C_draft)`, ≈ `0.91` if a missed claim costs ~10× an unneeded draft. Under Def B, `IN_TRANSIT` qualifies as `VERIFIED` (`open` in `auto` mode) only when `P(IN_TRANSIT) ≥ threshold` (a separate decision with its own cost ratio, `C_false_open / (C_false_open + C_draft)`; one shared `0.90` default keeps it simple); otherwise it stays `UNVERIFIED` (`draft`). Def A `IN_TRANSIT` → `NEEDS_REVIEW` likewise needs `P(IN_TRANSIT) ≥ threshold`. Invalid distributions (non-finite, outside `[0, 1]`, or summing above 1) fail closed to `UNKNOWN`. The model's probabilities are native but **uncalibrated**: in the local 8B `v1` eval, confident errors reached `0.96`, and even on `google/gemini-decision-2` (`20/20` on `v1`) the neighbor-handover trap was the lowest-confidence call (`0.72`, `P(skip) = 0.26`). Calibrating them per carrier against clerk decisions during the `dry_run` weeks comes before trusting any cut-off.
- **Transient outages vs. missing tracking:** If a carrier or API raises a transient error (timeout, HTTP 429, HTTP 5xx), affected orders become `SKIP` (`verification_deferred`) and retry in tomorrow's run instead of flooding clerks with drafts (a 1-day delay is negligible on a 14-day window; alert ops if down > 2 days). By contrast, a missing tracking number (`120111`) or missing page (`120110`) means verification is simply unavailable, so the order proceeds as an `UNVERIFIED` draft. A cache miss or auth/schema error aborts the run so stale state never produces claims.
- **Main false-claim path of `auto` mode:** Coarse `IN_TRANSIT` covers parcels that are not lost — `MS-2026-120116` (waiting in a pickup box until 4. 11.) and `MS-2026-120123` (out for delivery today) both score `≥ 0.96` on `google/gemini-decision-2` and would open as verified loss claims. Therefore **`auto` mode is not switched on until Claims answers Q1** (keeping rollout in `draft` mode until pickup-point / out-for-delivery handling is decided). All `NEEDS_REVIEW` items (`missing_order_number`, `missing_reporter`, `stale_status_picked_up`, `conflicting_duplicate`) land in a clerk-visible **daily digest / Mailship review queue**.
- **GDPR & hardening:** Production requires **EU data residency + Zero Data Retention (ZDR)** on the classification API (verify before enabling preview models, otherwise swap behind `TrackingClassifier`). Optional PII redaction is a design discussion point only — never brittle regexes that strip role nouns such as *„soused“*. Claim creation uses a **least-privilege create-only token**; idempotency is enforced by re-checking existing complaints immediately before creating.

## 4. Safe Rollout & Success Metrics

A single global mode switch drives phased rollout:

1. **Weeks 1–2 (`dry_run`):** Log decisions only (`target_claim_status = None`); compare against manual clerk decisions.
2. **Weeks 3–4 (`draft`):** Create all eligible claims as `draft` for human approval; measure edit/rejection rates.
3. **Week 5+ (`auto` — gated on Claims answering Q1):** Once Q1 is resolved (pickup-box and out-for-delivery policy), open **only** `VERIFIED` Def B claims as `open`; all `UNVERIFIED` claims and all Def A claims remain `draft`. Until Q1 is answered, rollout stays in `draft` mode.

**Production KPIs:** false-claim rate (opened claims later found delivered/not lost), sampled missed-claim rate (from `SKIP` pool), `retrack` vs. HTML fallback share, `UNKNOWN` rate, and cost/latency per daily run.
