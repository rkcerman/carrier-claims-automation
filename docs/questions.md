# Questions Before Production

## For the Claims Department

1. **Pickup-box holding period, out-for-delivery & failed-attempt shipments:** Should `carrier_picked_up` orders still within a pickup box's holding window (`MS-2026-120116`, waiting until 4. 11.), loaded for delivery (`MS-2026-120123`), or held at a depot after a failed delivery attempt on an undated page (`MS-2026-120118`) trigger a 14-day loss claim automatically, or wait until the holding period expires / redelivery fails?
2. **Brand-new clients without a reporter:** What is the fallback reporter policy when a client has neither a `reporters.csv` matrix entry nor any historical complaint (`Nový klient Zeta`: `MS-2026-120005`, `MS-2026-120122`)?
3. **Side effects of `draft` vs. `open`:** Does creating a `draft` vs. `open` claim in Mailship trigger automatic emails or notifications to the client, reporter, or carrier?
4. **Closed complaint with a different reason:** The brief skips any order matching an existing complaint in `complaints.json` (implemented literally). Should a **closed** complaint with a *different* reason (e.g. closed `not_collected_by_carrier` or `damaged`) block a later `loss` claim on the same order?
5. **Workflow for `UNKNOWN` / unverified candidates:** For cases like `KV2026100115` (delivered to neighbor, recipient denies receipt), `EX7710113` (not in carrier system), and `MS-2026-120111` (missing tracking number), do clerks prefer pre-created `draft` claims or a separate review queue?

## For Mailship Developers

1. **`retrack` API semantics:** Is `retrack` synchronous or asynchronous? What are its rate limits and batching options, and does it update the order status before read-back?
2. **Immutable `clientId`:** Does Mailship expose a stable `clientId` so reporter lookup does not rely on mutable client display names?
3. **Root cause of export anomalies:** Why do records arrive with `orderNumber: null` (`orderId 63e494e9`), `carrier: null` / `trackingUrl: null` (`MS-2026-120110`), and exact duplicate rows (`MS-2026-120101` rows #9 and #21)?
4. **GDPR / DPA constraints:** Which external LLM APIs and regions are approved under company DPA (EU data residency + Zero Data Retention) for processing carrier tracking pages?
