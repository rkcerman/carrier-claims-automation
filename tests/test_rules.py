"""Unit tests for rules.py: Prague/DST days, dedupe, reporter precedence, confidence gate."""

from __future__ import annotations

import math
from datetime import datetime, timezone

import pytest

from claims.models import (
    Action,
    Complaint,
    Order,
    Prediction,
    RolloutMode,
    TrackingState,
    VerificationStatus,
)
from claims.rules import (
    DEFAULT_RUN_AT,
    apply_confidence_gate,
    deduplicate_orders,
    parse_iso_aware,
    prague_calendar_days,
    resolve_reporter,
    target_status_for,
)


def _order(
    order_id: str,
    order_number: str | None = "MS-1",
    *,
    status: str = "waiting_for_carrier",
    updated_at: str = "2026-10-31T10:00:00+01:00",
) -> Order:
    return Order(
        order_id=order_id,
        order_number=order_number,
        client="Sportovna Alfa",
        carrier="Kurýr Vltava",
        shipping_method="Kurýr Vltava Standard",
        tracking_number="KV1",
        tracking_url="https://example.com/KV1",
        status=status,
        created_at="2026-10-30T10:00:00+01:00",
        packed_at="2026-10-31T10:00:00+01:00",
        shipped_at=None,
        updated_at=updated_at,
    )


def _pred(state: TrackingState, probs: dict[str, object]) -> Prediction:
    return Prediction(
        raw_state=state,
        probabilities=probs,  # type: ignore[arg-type]
        probability_source="native",
        model="test-model",
    )


def test_prague_calendar_days_late_evening_vs_utc() -> None:
    # 2026-10-31 23:40+01:00 == 2026-10-31 22:40Z; both Oct 31 in Prague -> 2 days before Nov 2.
    packed = parse_iso_aware("2026-10-31T23:40:00+01:00")
    assert packed is not None
    assert prague_calendar_days(packed, DEFAULT_RUN_AT) == 2

    # 2026-10-31 23:30Z == 2026-11-01 00:30+01:00 (already Nov 1 in Prague -> only 1 day).
    utc_late = parse_iso_aware("2026-10-31T23:30:00+00:00")
    assert utc_late is not None
    assert prague_calendar_days(utc_late, DEFAULT_RUN_AT) == 1


def test_prague_calendar_days_across_dst_fall_back() -> None:
    # Oct 25 2026 is DST fallback in Europe/Prague (+02:00 -> +01:00).
    before_dst = parse_iso_aware("2026-10-24T23:00:00+02:00")
    after_dst = parse_iso_aware("2026-10-26T00:10:00+01:00")
    assert before_dst is not None and after_dst is not None
    assert prague_calendar_days(before_dst, after_dst) == 2


def test_parse_iso_aware_rejects_naive_and_invalid() -> None:
    assert parse_iso_aware(None) is None
    assert parse_iso_aware("") is None
    assert parse_iso_aware("2026-11-01T10:00:00") is None
    assert parse_iso_aware("not-a-date") is None
    parsed = parse_iso_aware("2026-11-01T10:00:00Z")
    assert parsed == datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)


def test_deduplicate_exact_duplicate_ignores_updated_at() -> None:
    o1 = _order("id-1", "MS-100", updated_at="2026-10-31T10:00:00+01:00")
    o2 = _order("id-1", "MS-100", updated_at="2026-11-01T12:00:00+01:00")
    unique, conflicts, notices = deduplicate_orders([o1, o2])
    assert len(unique) == 1
    assert not conflicts
    assert len(notices) == 1


def test_deduplicate_conflicting_duplicate_flagged() -> None:
    o1 = _order("id-1", "MS-100", status="waiting_for_carrier")
    o2 = _order("id-1", "MS-100", status="carrier_picked_up")
    unique, conflicts, notices = deduplicate_orders([o1, o2])
    assert len(unique) == 1
    assert conflicts == {"MS-100"}
    assert len(notices) == 1


def test_deduplicate_two_null_order_numbers_kept_separate() -> None:
    o1 = _order("id-null-1", None)
    o2 = _order("id-null-2", None)
    unique, conflicts, notices = deduplicate_orders([o1, o2])
    assert [o.order_id for o in unique] == ["id-null-1", "id-null-2"]
    assert not conflicts
    assert not notices


def test_resolve_reporter_matrix_beats_history_and_newest_wins() -> None:
    complaints = [
        Complaint("c1", "O1", "Kosmetika Delta", "closed", "damaged", "eva.nova@x.example", "2026-09-30T09:00:00+02:00"),
        # Older UTC instant despite lexicographically later local clock string.
        Complaint("c2", "O2", "Hračky Epsilon", "closed", "damaged", "old@x.example", "2026-10-21T16:00:00+05:00"),
        Complaint("c3", "O3", "Hračky Epsilon", "open", "loss", "new@x.example", "2026-10-21T12:00:00+00:00"),
    ]
    matrix = {"Kosmetika Delta": "claims@kosmetika-delta.example"}
    assert resolve_reporter("Kosmetika Delta", matrix, complaints) == "claims@kosmetika-delta.example"
    assert resolve_reporter("Hračky Epsilon", matrix, complaints) == "new@x.example"
    assert resolve_reporter("Unknown Client", matrix, complaints) is None


@pytest.mark.parametrize(
    "bad_prob",
    [None, float("nan"), float("inf"), float("-inf"), -0.1, 1.1, True, False, "0.99"],
)
def test_confidence_gate_fails_closed_on_invalid_probabilities(bad_prob: object) -> None:
    # Def B blocking state -> downgrades to UNKNOWN
    eff, dg, ver = apply_confidence_gate(_pred(TrackingState.DELIVERED, {"DELIVERED": bad_prob}), "B", 0.90)
    assert (eff, dg, ver) == (TrackingState.UNKNOWN, True, False)

    # Def A IN_TRANSIT is a blocking state -> downgrades to UNKNOWN
    eff_a, dg_a, ver_a = apply_confidence_gate(_pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": bad_prob}), "A", 0.90)
    assert (eff_a, dg_a, ver_a) == (TrackingState.UNKNOWN, True, False)

    # Def B IN_TRANSIT stays IN_TRANSIT but unverified
    eff_b, dg_b, ver_b = apply_confidence_gate(_pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": bad_prob}), "B", 0.90)
    assert (eff_b, dg_b, ver_b) == (TrackingState.IN_TRANSIT, True, False)


def test_confidence_gate_threshold_behavior() -> None:
    assert apply_confidence_gate(_pred(TrackingState.DELIVERED, {"DELIVERED": 0.89}), "B", 0.90) == (
        TrackingState.UNKNOWN,
        True,
        False,
    )
    assert apply_confidence_gate(_pred(TrackingState.DELIVERED, {"DELIVERED": 0.90}), "B", 0.90) == (
        TrackingState.DELIVERED,
        False,
        False,
    )
    assert apply_confidence_gate(_pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.95}), "B", 0.90) == (
        TrackingState.IN_TRANSIT,
        False,
        True,
    )
    assert apply_confidence_gate(_pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.80}), "B", 0.90) == (
        TrackingState.IN_TRANSIT,
        True,
        False,
    )
    assert math.isfinite(0.90)


def test_confidence_gate_sums_skip_states() -> None:
    # Split between DELIVERED and RETURNING is still a confident skip; reports the larger.
    pred = _pred(TrackingState.DELIVERED, {"DELIVERED": 0.50, "RETURNING": 0.45, "IN_TRANSIT": 0.05})
    assert apply_confidence_gate(pred, "B", 0.90) == (TrackingState.DELIVERED, False, False)
    pred = _pred(TrackingState.RETURNING, {"DELIVERED": 0.30, "RETURNING": 0.65, "UNKNOWN": 0.05})
    assert apply_confidence_gate(pred, "A", 0.90) == (TrackingState.RETURNING, False, False)


def test_confidence_gate_checks_skip_sum_before_top_class() -> None:
    # Top class IN_TRANSIT, but P(skip) = 0.52 >= 0.50 -> skip wins at a low threshold.
    pred = _pred(TrackingState.IN_TRANSIT, {"DELIVERED": 0.26, "RETURNING": 0.26, "IN_TRANSIT": 0.48})
    assert apply_confidence_gate(pred, "B", 0.50) == (TrackingState.DELIVERED, False, False)


def test_confidence_gate_def_a_in_transit_uses_its_own_probability() -> None:
    pred = _pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.92, "DELIVERED": 0.08})
    assert apply_confidence_gate(pred, "A", 0.90) == (TrackingState.IN_TRANSIT, False, False)
    pred = _pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.85, "DELIVERED": 0.15})
    assert apply_confidence_gate(pred, "A", 0.90) == (TrackingState.UNKNOWN, True, False)


def test_confidence_gate_rejects_distribution_summing_above_one() -> None:
    pred = _pred(TrackingState.DELIVERED, {"DELIVERED": 0.95, "RETURNING": 0.95})
    assert apply_confidence_gate(pred, "B", 0.90) == (TrackingState.UNKNOWN, True, False)


def test_confidence_gate_invalid_secondary_class_fails_closed() -> None:
    pred = _pred(TrackingState.DELIVERED, {"DELIVERED": 0.97, "RETURNING": float("nan")})
    assert apply_confidence_gate(pred, "B", 0.90) == (TrackingState.UNKNOWN, True, False)


def test_confidence_gate_rejects_unknown_probability_keys() -> None:
    pred = _pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.95, "LOST": 0.60})
    assert apply_confidence_gate(pred, "B", 0.90) == (TrackingState.IN_TRANSIT, True, False)


def test_confidence_gate_fails_closed_on_self_reported_source() -> None:
    pred = Prediction(
        raw_state=TrackingState.DELIVERED,
        probabilities={"DELIVERED": 1.0},
        probability_source="self-reported",
        model="prompted-llm",
    )
    assert apply_confidence_gate(pred, "B", 0.90) == (TrackingState.UNKNOWN, True, False)


@pytest.mark.parametrize("bad_threshold", [0.0, -0.5, 1.01, 90.0, float("nan"), float("inf"), True])
def test_confidence_gate_rejects_invalid_threshold(bad_threshold: object) -> None:
    pred = _pred(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.99})
    with pytest.raises(ValueError, match="threshold"):
        apply_confidence_gate(pred, "B", bad_threshold)  # type: ignore[arg-type]


def test_resolve_reporter_strips_whitespace_and_ignores_blank_newer_complaint() -> None:
    complaints = [
        Complaint("c1", "O1", "Hračky Epsilon ", "closed", "damaged", "valid@x.example", "2026-10-01T10:00:00+02:00"),
        Complaint("c2", "O2", " Hračky Epsilon", "open", "loss", "   ", "2026-10-20T10:00:00+02:00"),
    ]
    matrix = {"Kosmetika Delta": "claims@kosmetika-delta.example"}
    assert resolve_reporter(" Kosmetika Delta ", matrix, complaints) == "claims@kosmetika-delta.example"
    assert resolve_reporter("Hračky Epsilon", matrix, complaints) == "valid@x.example"


def test_target_status_for_rollout_modes() -> None:
    assert target_status_for(Action.SKIP, "B", VerificationStatus.NOT_NEEDED, RolloutMode.AUTO) is None
    assert target_status_for(Action.CREATE, "B", VerificationStatus.VERIFIED, RolloutMode.DRY_RUN) is None
    assert target_status_for(Action.CREATE, "B", VerificationStatus.VERIFIED, RolloutMode.DRAFT) == "draft"
    assert target_status_for(Action.CREATE, "B", VerificationStatus.VERIFIED, RolloutMode.AUTO) == "open"
    assert target_status_for(Action.CREATE, "B", VerificationStatus.UNVERIFIED, RolloutMode.AUTO) == "draft"
    assert target_status_for(Action.CREATE, "A", VerificationStatus.UNVERIFIED, RolloutMode.AUTO) == "draft"
