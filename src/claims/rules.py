"""Pure deterministic rule helpers shared by the engine and evaluator."""

from __future__ import annotations

import math
from dataclasses import asdict
from datetime import datetime
from zoneinfo import ZoneInfo

from claims.models import (
    Action,
    Complaint,
    DefinitionId,
    Order,
    Prediction,
    RolloutMode,
    TargetClaimStatus,
    TrackingState,
    VerificationStatus,
)

PRAGUE_TZ = ZoneInfo("Europe/Prague")
DEFAULT_RUN_AT = datetime(2026, 11, 2, 7, 30, 0, tzinfo=PRAGUE_TZ)
DEFAULT_CONFIDENCE_THRESHOLD = 0.90

# Only the timestamp-field mapping lives in code; statuses, windows, reasons,
# and excluded shipping methods come dynamically from rules.yaml.
TIMESTAMP_FIELD_BY_DEF: dict[DefinitionId, str] = {
    "A": "packed_at",
    "B": "shipped_at",
}


def parse_iso_aware(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string requiring an explicit timezone offset."""
    if value is None or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt


def prague_calendar_days(since: datetime, run_at: datetime) -> int:
    """Whole calendar-day difference as seen on the Europe/Prague calendar."""
    return (run_at.astimezone(PRAGUE_TZ).date() - since.astimezone(PRAGUE_TZ).date()).days


def _dedupe_fingerprint(order: Order) -> dict[str, object]:
    """Compare all order fields except updated_at for exact-duplicate checks."""
    data = asdict(order)
    data.pop("updated_at", None)
    return data


def deduplicate_orders(
    orders: list[Order],
) -> tuple[list[Order], set[str], list[str]]:
    """Deduplicate orders by orderNumber (falling back to orderId when blank).

    Returns (unique_orders, conflicting_keys, deduplicated_notices).
    Multiple orderNumber=None rows have distinct orderIds and are never collapsed.
    """
    unique: list[Order] = []
    seen_index: dict[str, int] = {}
    seen_fingerprints: dict[str, dict[str, object]] = {}
    conflicting_keys: set[str] = set()
    notices: list[str] = []

    for row_num, order in enumerate(orders, start=1):
        key = dedupe_key(order)
        fp = _dedupe_fingerprint(order)
        if key not in seen_index:
            seen_index[key] = len(unique)
            seen_fingerprints[key] = fp
            unique.append(order)
            continue

        if fp == seen_fingerprints[key]:
            notices.append(
                f"Deduplicated exact duplicate row #{row_num} for {key} (orderId={order.order_id})"
            )
        else:
            conflicting_keys.add(key)
            notices.append(
                f"Detected conflicting duplicate row #{row_num} for {key} (orderId={order.order_id})"
            )

    return unique, conflicting_keys, notices


def dedupe_key(order: Order) -> str:
    """Return non-blank orderNumber, otherwise orderId."""
    if order.order_number is not None and order.order_number.strip():
        return order.order_number.strip()
    return order.order_id


def is_valid_probability(value: object) -> bool:
    """Strict probability check: finite float/int (not bool) within [0.0, 1.0]."""
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and 0.0 <= float(value) <= 1.0
    )


def validate_threshold(threshold: object) -> float:
    """Validate confidence threshold strictly within (0.0, 1.0]."""
    if not is_valid_probability(threshold) or float(threshold) <= 0.0:
        raise ValueError(f"Confidence threshold must be finite and in (0.0, 1.0], got {threshold!r}")
    return float(threshold)


SKIP_STATES: tuple[TrackingState, ...] = (TrackingState.DELIVERED, TrackingState.RETURNING)
KNOWN_STATE_KEYS: frozenset[str] = frozenset(s.value for s in TrackingState)
PROBABILITY_SUM_TOLERANCE = 0.01


def class_distribution(prediction: Prediction) -> dict[TrackingState, float] | None:
    """All four class probabilities (a missing class counts as 0.0).

    Returns None when any key is unrecognized, any value is invalid, or the total
    exceeds 1 + tolerance, so callers fail closed.
    """
    for key, value in prediction.probabilities.items():
        if key not in KNOWN_STATE_KEYS or not is_valid_probability(value):
            return None
    probs: dict[TrackingState, float] = {
        state: float(prediction.probabilities.get(state.value, 0.0)) for state in TrackingState
    }
    if sum(probs.values()) > 1.0 + PROBABILITY_SUM_TOLERANCE:
        return None
    return probs


def skip_probability(prediction: Prediction) -> float | None:
    """P(DELIVERED) + P(RETURNING): both states lead to the same action (skip the claim)."""
    probs = class_distribution(prediction)
    if probs is None:
        return None
    return sum(probs[s] for s in SKIP_STATES)


def apply_confidence_gate(
    prediction: Prediction,
    definition: DefinitionId,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> tuple[TrackingState, bool, bool]:
    """Apply the fail-closed confidence gate to the model's full class distribution.

    Returns (effective_state, low_confidence_downgrade, is_verified_in_transit).
    The gate makes two separate decisions, checked in this order:
    1. Skip vs. claim: skip only if P(DELIVERED) + P(RETURNING) >= threshold; the
       effective state is whichever of the two is larger. Checked first, whatever
       the top class is.
    2. P(IN_TRANSIT) >= threshold: Def B -> verified (may auto-open);
       Def A -> IN_TRANSIT (routed to NEEDS_REVIEW by the engine).
    Otherwise Def B top-class IN_TRANSIT stays IN_TRANSIT but unverified, and
    everything else becomes UNKNOWN. Invalid distributions skip steps 1-2 (fail closed).
    One threshold serves both decisions for simplicity; their error costs differ.
    """
    threshold = validate_threshold(threshold)
    raw_state = prediction.raw_state
    probs = class_distribution(prediction) if prediction.probability_source == "native" else None

    if probs is not None:
        if sum(probs[s] for s in SKIP_STATES) >= threshold:
            return max(SKIP_STATES, key=probs.__getitem__), False, False
        if probs[TrackingState.IN_TRANSIT] >= threshold:
            return TrackingState.IN_TRANSIT, False, definition == "B"

    if definition == "B" and raw_state == TrackingState.IN_TRANSIT:
        return TrackingState.IN_TRANSIT, True, False
    return TrackingState.UNKNOWN, raw_state != TrackingState.UNKNOWN, False


def resolve_reporter(
    client: str,
    reporters_matrix: dict[str, str],
    complaints: list[Complaint],
) -> str | None:
    """Resolve reporter email: matrix beats history; history picks newest createdAt."""
    client_key = client.strip()
    matrix_email = reporters_matrix.get(client_key)
    if matrix_email is not None and matrix_email.strip():
        return matrix_email.strip()

    best_dt: datetime | None = None
    best_email: str | None = None
    for complaint in complaints:
        if complaint.client.strip() != client_key:
            continue
        email = complaint.reporter.strip()
        if not email:
            continue
        parsed = parse_iso_aware(complaint.created_at)
        if parsed is None:
            continue
        if best_dt is None or parsed > best_dt:
            best_dt = parsed
            best_email = email
    return best_email or None


def target_status_for(
    action: Action,
    definition: DefinitionId | None,
    verification: VerificationStatus,
    mode: RolloutMode,
) -> TargetClaimStatus | None:
    """Determine target claim status under the global rollout mode switch."""
    if action != Action.CREATE:
        return None
    if mode == RolloutMode.DRY_RUN:
        return None
    if mode == RolloutMode.DRAFT:
        return "draft"
    # AUTO mode: only verified Def B claims open directly; Def A and unverified stay draft.
    if definition == "B" and verification == VerificationStatus.VERIFIED:
        return "open"
    return "draft"
