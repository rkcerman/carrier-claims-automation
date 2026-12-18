"""Core data contracts for the Mailstep claims decision engine and evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

DefinitionId = Literal["A", "B"]
ProbabilitySource = Literal["native", "self-reported"]
TargetClaimStatus = Literal["draft", "open"]


class TrackingState(StrEnum):
    """Strictly the four tracking states shared by labels and the classifier."""

    DELIVERED = "DELIVERED"
    IN_TRANSIT = "IN_TRANSIT"
    RETURNING = "RETURNING"
    UNKNOWN = "UNKNOWN"


class VerificationStatus(StrEnum):
    """Whether a claim decision was backed by a confident tracking verification."""

    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    NOT_NEEDED = "NOT_NEEDED"


class Action(StrEnum):
    """Strictly three decision outcomes."""

    CREATE = "CREATE"
    SKIP = "SKIP"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class RolloutMode(StrEnum):
    """Global rollout switch for claim creation."""

    DRY_RUN = "dry_run"
    DRAFT = "draft"
    AUTO = "auto"


class DecisionReason(StrEnum):
    """Typed reason codes for every Decision outcome."""

    NOT_COLLECTED_BY_CARRIER = "not_collected_by_carrier"
    LOSS = "loss"
    BELOW_MIN_DAYS = "below_min_days"
    INELIGIBLE_STATUS = "ineligible_status"
    EXCLUDED_SHIPPING_METHOD = "excluded_shipping_method"
    EXISTING_COMPLAINT = "existing_complaint"
    EXISTING_RETURN = "existing_return"
    TRACKING_DELIVERED = "tracking_delivered"
    TRACKING_RETURNING = "tracking_returning"
    STALE_STATUS_PICKED_UP = "stale_status_picked_up"
    VERIFICATION_DEFERRED = "verification_deferred"
    MISSING_ORDER_NUMBER = "missing_order_number"
    MISSING_STATUS_TIMESTAMP = "missing_status_timestamp"
    MISSING_REPORTER = "missing_reporter"
    CONFLICTING_DUPLICATE = "conflicting_duplicate"


class TransientVerificationError(RuntimeError):
    """Raised on transient carrier/API errors (timeout, HTTP 429, HTTP 5xx).

    The engine converts this to SKIP (verification_deferred) so tomorrow's run
    retries instead of flooding clerks with drafts.
    """


class CacheMissError(RuntimeError):
    """Raised when an offline prediction cache does not contain the requested key.

    The engine intentionally does NOT catch this error: a stale or incomplete
    cache must abort the run rather than silently creating claims.
    """


@dataclass(frozen=True)
class DefinitionRule:
    """Single claim definition loaded dynamically from rules.yaml."""

    definition_id: DefinitionId
    name: str
    status: str
    min_days_in_status: int
    complaint_reason: DecisionReason
    excluded_shipping_methods: frozenset[str]


@dataclass(frozen=True)
class RulesConfig:
    """All claim definitions loaded from rules.yaml."""

    definitions: dict[DefinitionId, DefinitionRule]

    def by_status(self, status: str) -> DefinitionRule | None:
        for rule in self.definitions.values():
            if rule.status == status:
                return rule
        return None


@dataclass(frozen=True)
class Order:
    """Single row from Mailship orders.json export."""

    order_id: str
    order_number: str | None
    client: str
    carrier: str | None
    shipping_method: str
    tracking_number: str | None
    tracking_url: str | None
    status: str
    created_at: str | None
    packed_at: str | None
    shipped_at: str | None
    updated_at: str | None


@dataclass(frozen=True)
class Complaint:
    """Single record from complaints.json."""

    complaint_id: str
    order_number: str
    client: str
    status: str
    reason: str
    reporter: str
    created_at: str


@dataclass(frozen=True)
class ReturnRecord:
    """Single WMS return record from returns.json."""

    return_id: str
    order_number: str
    status: str
    created_at: str


@dataclass(frozen=True)
class TrackingLabel:
    """Ground-truth label row from tracking/labels.csv."""

    file: str
    carrier: str
    tracking_number: str
    expected_state: TrackingState
    note: str


@dataclass(frozen=True)
class Prediction:
    """Model or cached prediction for one cleaned tracking page."""

    raw_state: TrackingState
    probabilities: dict[str, float]
    probability_source: ProbabilitySource
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    created_at: str = ""
    file: str = ""


@dataclass(frozen=True)
class Decision:
    """Outcome for one deduplicated order."""

    order_id: str
    order_number: str | None
    client: str
    definition: DefinitionId | None
    action: Action
    reason: DecisionReason
    verification: VerificationStatus
    tracking_state: TrackingState | None
    tracking_unavailable_reason: str | None
    low_confidence_downgrade: bool
    reporter: str | None
    target_claim_status: TargetClaimStatus | None


@dataclass(frozen=True)
class BatchResult:
    """Output of a single daily batch run."""

    decisions: list[Decision] = field(default_factory=list)
    deduplicated_notices: list[str] = field(default_factory=list)
