"""Pure engine tests against case-study fixtures using a ground-truth dict stub."""

from __future__ import annotations

from pathlib import Path

import pytest

from claims.engine import evaluate_batch
from claims.loaders import (
    load_complaints,
    load_labels,
    load_orders,
    load_reporters,
    load_returns,
    load_rules,
)
from claims.models import (
    Action,
    CacheMissError,
    DecisionReason,
    Order,
    Prediction,
    RolloutMode,
    TrackingState,
    TransientVerificationError,
    VerificationStatus,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _load_fixtures():
    return (
        load_orders(DATA_DIR / "orders.json"),
        load_complaints(DATA_DIR / "complaints.json"),
        load_returns(DATA_DIR / "returns.json"),
        load_reporters(DATA_DIR / "reporters.csv"),
        load_rules(DATA_DIR / "rules.yaml"),
        load_labels(DATA_DIR / "tracking" / "labels.csv"),
    )


def _gt_stub(labels):
    mapping = {lbl.tracking_number: lbl.expected_state for lbl in labels}

    def verify(tracking_number: str) -> Prediction | None:
        state = mapping.get(tracking_number)
        if state is None:
            return None
        return Prediction(
            raw_state=state,
            probabilities={state.value: 1.0},
            probability_source="native",
            model="gt-stub",
        )

    return verify


def test_fixtures_ground_truth_tallies_and_reporters() -> None:
    orders, complaints, returns, reporters, rules, labels = _load_fixtures()
    assert len(orders) == 33

    result = evaluate_batch(
        orders,
        complaints,
        returns,
        reporters,
        rules,
        verify=_gt_stub(labels),
        mode=RolloutMode.AUTO,
    )
    assert len(result.decisions) == 32
    assert len(result.deduplicated_notices) == 1
    assert "MS-2026-120101" in result.deduplicated_notices[0]

    by_num = {d.order_number: d for d in result.decisions if d.order_number is not None}

    create_a_unver = sorted(
        d.order_number for d in result.decisions
        if d.action == Action.CREATE and d.definition == "A" and d.verification == VerificationStatus.UNVERIFIED
    )
    create_b_ver = sorted(
        d.order_number for d in result.decisions
        if d.action == Action.CREATE and d.definition == "B" and d.verification == VerificationStatus.VERIFIED
    )
    create_b_unver = sorted(
        d.order_number for d in result.decisions
        if d.action == Action.CREATE and d.definition == "B" and d.verification == VerificationStatus.UNVERIFIED
    )
    needs_review = sorted(
        (d.order_number or d.order_id[:8]) for d in result.decisions
        if d.action == Action.NEEDS_REVIEW
    )
    skipped = sorted(
        d.order_number for d in result.decisions
        if d.action == Action.SKIP
    )

    assert create_a_unver == [
        "MS-2026-120001", "MS-2026-120006", "MS-2026-120007", "MS-2026-120008",
    ]
    assert create_b_ver == [
        "MS-2026-120101", "MS-2026-120112", "MS-2026-120114",
        "MS-2026-120116", "MS-2026-120118", "MS-2026-120123",
    ]
    assert create_b_unver == [
        "MS-2026-120110", "MS-2026-120111", "MS-2026-120113", "MS-2026-120115",
    ]
    assert needs_review == ["63e494e9", "MS-2026-120005", "MS-2026-120122"]
    assert skipped == [
        "MS-2026-120002", "MS-2026-120003", "MS-2026-120004",
        "MS-2026-120102", "MS-2026-120103", "MS-2026-120104",
        "MS-2026-120105", "MS-2026-120106", "MS-2026-120107",
        "MS-2026-120108", "MS-2026-120109", "MS-2026-120117",
        "MS-2026-120120", "MS-2026-120124", "MS-2026-120125",
    ]

    # Auto mode target statuses: verified Def B -> open; unverified / Def A -> draft.
    for num in create_b_ver:
        assert by_num[num].target_claim_status == "open"
    for num in create_a_unver + create_b_unver:
        assert by_num[num].target_claim_status == "draft"

    # Stale-status mismatch evidence.
    for num in ("MS-2026-120105", "MS-2026-120117", "MS-2026-120124"):
        assert by_num[num].reason == DecisionReason.TRACKING_DELIVERED

    # Missing tracking number vs missing page reasons.
    assert by_num["MS-2026-120111"].tracking_unavailable_reason == "no_tracking_number"
    assert by_num["MS-2026-120110"].tracking_unavailable_reason == "page_missing"

    # Pinned reporter expectations on every CREATE.
    expected_reporters = {
        "jana.svobodova@sportovna-alfa.example": [
            "MS-2026-120001", "MS-2026-120007", "MS-2026-120101",
            "MS-2026-120110", "MS-2026-120114", "MS-2026-120118",
        ],
        "tomas.velky@hracky-epsilon.example": ["MS-2026-120006", "MS-2026-120112"],
        "claims@kosmetika-delta.example": ["MS-2026-120008", "MS-2026-120115"],
        "reklamace@velkoobchod-gama.example": ["MS-2026-120113", "MS-2026-120123"],
        "petr.kral@bylinkarna-beta.example": ["MS-2026-120111", "MS-2026-120116"],
    }
    for email, order_nums in expected_reporters.items():
        for num in order_nums:
            assert by_num[num].reporter == email, f"Wrong reporter for {num}"


def test_def_a_synthetic_tracking_branches() -> None:
    _, complaints, returns, reporters, rules, _ = _load_fixtures()
    order_a = Order(
        order_id="a-1",
        order_number="MS-A-1",
        client="Sportovna Alfa",
        carrier="Kurýr Vltava",
        shipping_method="Kurýr Vltava Standard",
        tracking_number="TRK-A",
        tracking_url="https://example.com/TRK-A",
        status="waiting_for_carrier",
        created_at="2026-10-29T10:00:00+01:00",
        packed_at="2026-10-30T10:00:00+01:00",
        shipped_at=None,
        updated_at="2026-10-30T10:00:00+01:00",
    )

    def run_with(pred: Prediction):
        return evaluate_batch(
            [order_a], complaints, returns, reporters, rules,
            verify=lambda _: pred,
            mode=RolloutMode.AUTO,
        ).decisions[0]

    # IN_TRANSIT confident -> NEEDS_REVIEW (stale_status_picked_up)
    d_it = run_with(Prediction(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.95}, "native", "stub"))
    assert (d_it.action, d_it.reason) == (Action.NEEDS_REVIEW, DecisionReason.STALE_STATUS_PICKED_UP)

    # IN_TRANSIT low-confidence -> downgraded to UNKNOWN -> CREATE Def A unverified draft
    d_it_low = run_with(Prediction(TrackingState.IN_TRANSIT, {"IN_TRANSIT": 0.60}, "native", "stub"))
    assert (d_it_low.action, d_it_low.verification, d_it_low.low_confidence_downgrade, d_it_low.target_claim_status) == (
        Action.CREATE, VerificationStatus.UNVERIFIED, True, "draft",
    )

    # DELIVERED -> SKIP
    d_del = run_with(Prediction(TrackingState.DELIVERED, {"DELIVERED": 0.99}, "native", "stub"))
    assert (d_del.action, d_del.reason) == (Action.SKIP, DecisionReason.TRACKING_DELIVERED)

    # RETURNING -> SKIP
    d_ret = run_with(Prediction(TrackingState.RETURNING, {"RETURNING": 0.99}, "native", "stub"))
    assert (d_ret.action, d_ret.reason) == (Action.SKIP, DecisionReason.TRACKING_RETURNING)


def test_transient_error_defers_while_cache_miss_aborts() -> None:
    orders, complaints, returns, reporters, rules, _ = _load_fixtures()
    target = next(o for o in orders if o.order_number == "MS-2026-120101")

    def raise_transient(_: str) -> Prediction | None:
        raise TransientVerificationError("HTTP 503 timeout")

    res = evaluate_batch([target], complaints, returns, reporters, rules, verify=raise_transient)
    assert res.decisions[0].action == Action.SKIP
    assert res.decisions[0].reason == DecisionReason.VERIFICATION_DEFERRED

    def raise_cache_miss(_: str) -> Prediction | None:
        raise CacheMissError("missing entry")

    with pytest.raises(CacheMissError):
        evaluate_batch([target], complaints, returns, reporters, rules, verify=raise_cache_miss)


def test_two_null_order_numbers_both_reach_needs_review() -> None:
    _, complaints, returns, reporters, rules, _ = _load_fixtures()
    base = dict(
        order_number=None,
        client="Sportovna Alfa",
        carrier="Kurýr Vltava",
        shipping_method="Kurýr Vltava Standard",
        tracking_number="TRK-1",
        tracking_url=None,
        status="carrier_picked_up",
        created_at="2026-10-01T10:00:00+02:00",
        packed_at="2026-10-02T10:00:00+02:00",
        shipped_at="2026-10-03T10:00:00+02:00",
        updated_at="2026-10-03T10:00:00+02:00",
    )
    res = evaluate_batch(
        [Order(order_id="null-1", **base), Order(order_id="null-2", **base)],
        complaints, returns, reporters, rules,
        verify=lambda _: None,
    )
    assert len(res.decisions) == 2
    assert all(
        d.action == Action.NEEDS_REVIEW and d.reason == DecisionReason.MISSING_ORDER_NUMBER
        for d in res.decisions
    )
