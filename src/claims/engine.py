"""Pure in-memory deterministic decision engine (zero HTML, zero file I/O)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from claims.loaders import normalize_method
from claims.models import (
    Action,
    BatchResult,
    Complaint,
    Decision,
    DecisionReason,
    DefinitionId,
    Order,
    Prediction,
    ReturnRecord,
    RolloutMode,
    RulesConfig,
    TrackingState,
    TransientVerificationError,
    VerificationStatus,
)
from claims.rules import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_RUN_AT,
    TIMESTAMP_FIELD_BY_DEF,
    apply_confidence_gate,
    dedupe_key,
    deduplicate_orders,
    parse_iso_aware,
    prague_calendar_days,
    resolve_reporter,
    target_status_for,
)

VerifyFn = Callable[[str], Prediction | None]


def _make_decision(
    order: Order,
    *,
    definition: DefinitionId | None,
    action: Action,
    reason: DecisionReason,
    verification: VerificationStatus,
    mode: RolloutMode,
    tracking_state: TrackingState | None = None,
    tracking_unavailable_reason: str | None = None,
    low_confidence_downgrade: bool = False,
    reporter: str | None = None,
) -> Decision:
    return Decision(
        order_id=order.order_id,
        order_number=order.order_number,
        client=order.client,
        definition=definition,
        action=action,
        reason=reason,
        verification=verification,
        tracking_state=tracking_state,
        tracking_unavailable_reason=tracking_unavailable_reason,
        low_confidence_downgrade=low_confidence_downgrade,
        reporter=reporter,
        target_claim_status=target_status_for(action, definition, verification, mode),
    )


def evaluate_batch(
    orders: list[Order],
    complaints: list[Complaint],
    returns: list[ReturnRecord],
    reporters_matrix: dict[str, str],
    rules: RulesConfig,
    *,
    verify: VerifyFn,
    run_at: datetime = DEFAULT_RUN_AT,
    mode: RolloutMode = RolloutMode.DRY_RUN,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> BatchResult:
    """Evaluate a daily batch of orders through the 9-step deterministic pipeline."""
    # Step 1: Deduplication
    unique_orders, conflicting_keys, notices = deduplicate_orders(orders)

    existing_complaints = {c.order_number.strip() for c in complaints}
    existing_returns = {r.order_number.strip() for r in returns}

    decisions: list[Decision] = []
    for order in unique_orders:
        key = dedupe_key(order)
        if key in conflicting_keys:
            decisions.append(
                _make_decision(
                    order,
                    definition=None,
                    action=Action.NEEDS_REVIEW,
                    reason=DecisionReason.CONFLICTING_DUPLICATE,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        # Step 2: Data integrity (orderNumber must be present and non-blank)
        if order.order_number is None or not order.order_number.strip():
            decisions.append(
                _make_decision(
                    order,
                    definition=None,
                    action=Action.NEEDS_REVIEW,
                    reason=DecisionReason.MISSING_ORDER_NUMBER,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        order_num = order.order_number.strip()

        # Step 3: Status eligibility against rules.yaml
        rule = rules.by_status(order.status)
        if rule is None:
            decisions.append(
                _make_decision(
                    order,
                    definition=None,
                    action=Action.SKIP,
                    reason=DecisionReason.INELIGIBLE_STATUS,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        def_id = rule.definition_id

        # Step 4: Prague calendar days (packedAt for A, shippedAt for B; never updatedAt)
        ts_field = TIMESTAMP_FIELD_BY_DEF[def_id]
        raw_ts = getattr(order, ts_field)
        parsed_ts = parse_iso_aware(raw_ts)
        if parsed_ts is None:
            decisions.append(
                _make_decision(
                    order,
                    definition=def_id,
                    action=Action.NEEDS_REVIEW,
                    reason=DecisionReason.MISSING_STATUS_TIMESTAMP,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        days_in_status = prague_calendar_days(parsed_ts, run_at)
        if days_in_status < rule.min_days_in_status:
            decisions.append(
                _make_decision(
                    order,
                    definition=def_id,
                    action=Action.SKIP,
                    reason=DecisionReason.BELOW_MIN_DAYS,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        # Step 5: Excluded shipping methods
        if normalize_method(order.shipping_method) in rule.excluded_shipping_methods:
            decisions.append(
                _make_decision(
                    order,
                    definition=def_id,
                    action=Action.SKIP,
                    reason=DecisionReason.EXCLUDED_SHIPPING_METHOD,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        # Step 6: Existing complaint (any status) & WMS return (any status)
        if order_num in existing_complaints:
            decisions.append(
                _make_decision(
                    order,
                    definition=def_id,
                    action=Action.SKIP,
                    reason=DecisionReason.EXISTING_COMPLAINT,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        if order_num in existing_returns:
            decisions.append(
                _make_decision(
                    order,
                    definition=def_id,
                    action=Action.SKIP,
                    reason=DecisionReason.EXISTING_RETURN,
                    verification=VerificationStatus.NOT_NEEDED,
                    mode=mode,
                )
            )
            continue

        # Step 7: Tracking verification & shared confidence gate
        tracking_state: TrackingState | None = None
        tracking_unavailable_reason: str | None = None
        low_confidence_downgrade = False
        verification = VerificationStatus.UNVERIFIED

        tracking_num = order.tracking_number.strip() if order.tracking_number else ""
        if not tracking_num:
            tracking_unavailable_reason = "no_tracking_number"
        else:
            try:
                prediction = verify(tracking_num)
            except TransientVerificationError:
                decisions.append(
                    _make_decision(
                        order,
                        definition=def_id,
                        action=Action.SKIP,
                        reason=DecisionReason.VERIFICATION_DEFERRED,
                        verification=VerificationStatus.NOT_NEEDED,
                        mode=mode,
                        tracking_unavailable_reason="transient_error",
                    )
                )
                continue
            # CacheMissError and all other exceptions propagate intentionally.

            if prediction is None:
                tracking_unavailable_reason = "page_missing"
            else:
                effective_state, low_confidence_downgrade, verified_in_transit = (
                    apply_confidence_gate(prediction, def_id, threshold)
                )
                tracking_state = effective_state

                if effective_state == TrackingState.DELIVERED:
                    decisions.append(
                        _make_decision(
                            order,
                            definition=def_id,
                            action=Action.SKIP,
                            reason=DecisionReason.TRACKING_DELIVERED,
                            verification=VerificationStatus.NOT_NEEDED,
                            mode=mode,
                            tracking_state=effective_state,
                            low_confidence_downgrade=low_confidence_downgrade,
                        )
                    )
                    continue

                if effective_state == TrackingState.RETURNING:
                    decisions.append(
                        _make_decision(
                            order,
                            definition=def_id,
                            action=Action.SKIP,
                            reason=DecisionReason.TRACKING_RETURNING,
                            verification=VerificationStatus.NOT_NEEDED,
                            mode=mode,
                            tracking_state=effective_state,
                            low_confidence_downgrade=low_confidence_downgrade,
                        )
                    )
                    continue

                if def_id == "A" and effective_state == TrackingState.IN_TRANSIT:
                    decisions.append(
                        _make_decision(
                            order,
                            definition=def_id,
                            action=Action.NEEDS_REVIEW,
                            reason=DecisionReason.STALE_STATUS_PICKED_UP,
                            verification=VerificationStatus.NOT_NEEDED,
                            mode=mode,
                            tracking_state=effective_state,
                            low_confidence_downgrade=low_confidence_downgrade,
                        )
                    )
                    continue

                if def_id == "B" and verified_in_transit:
                    verification = VerificationStatus.VERIFIED

        # Step 8: Reporter resolution (strictly AFTER verification)
        reporter = resolve_reporter(order.client, reporters_matrix, complaints)
        if reporter is None:
            decisions.append(
                _make_decision(
                    order,
                    definition=def_id,
                    action=Action.NEEDS_REVIEW,
                    reason=DecisionReason.MISSING_REPORTER,
                    verification=verification,
                    mode=mode,
                    tracking_state=tracking_state,
                    tracking_unavailable_reason=tracking_unavailable_reason,
                    low_confidence_downgrade=low_confidence_downgrade,
                )
            )
            continue

        # Step 9: Eligible CREATE with rollout-mode target_claim_status
        decisions.append(
            _make_decision(
                order,
                definition=def_id,
                action=Action.CREATE,
                reason=rule.complaint_reason,
                verification=verification,
                mode=mode,
                tracking_state=tracking_state,
                tracking_unavailable_reason=tracking_unavailable_reason,
                low_confidence_downgrade=low_confidence_downgrade,
                reporter=reporter,
            )
        )

    return BatchResult(decisions=decisions, deduplicated_notices=notices)
