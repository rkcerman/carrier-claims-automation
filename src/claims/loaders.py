"""Pure file loaders with strict schema checks for case-study fixtures."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, cast

import yaml

from claims.models import (
    Complaint,
    DecisionReason,
    DefinitionId,
    DefinitionRule,
    Order,
    ReturnRecord,
    RulesConfig,
    TrackingLabel,
    TrackingState,
)


def normalize_method(value: str) -> str:
    """Normalize shipping method for case/whitespace-insensitive matching."""
    return " ".join(value.split()).casefold()


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{context}: missing or invalid string field {key!r}")
    return val


def _optional_str(mapping: dict[str, Any], key: str, context: str) -> str | None:
    val = mapping.get(key)
    if val is None:
        return None
    if not isinstance(val, str):
        raise ValueError(f"{context}: expected str or null for {key!r}")
    return val


def load_rules(path: Path) -> RulesConfig:
    """Load and validate claim definitions from rules.yaml via yaml.safe_load."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("definitions"), dict):
        raise ValueError(f"{path}: expected top-level mapping with 'definitions'")

    definitions: dict[DefinitionId, DefinitionRule] = {}
    for def_key, body in raw["definitions"].items():
        if def_key not in ("A", "B"):
            raise ValueError(f"{path}: unexpected definition key {def_key!r}")
        if not isinstance(body, dict):
            raise ValueError(f"{path}: definition {def_key!r} must be a mapping")
        ctx = f"{path}:definitions.{def_key}"
        name = _require_str(body, "name", ctx)
        status = _require_str(body, "status", ctx)
        min_days = body.get("minDaysInStatus")
        if isinstance(min_days, bool) or not isinstance(min_days, int) or min_days < 0:
            raise ValueError(f"{ctx}: invalid minDaysInStatus={min_days!r}")
        reason_str = _require_str(body, "complaintReason", ctx)
        try:
            complaint_reason = DecisionReason(reason_str)
        except ValueError as exc:
            raise ValueError(f"{ctx}: unknown complaintReason {reason_str!r}") from exc
        excluded_raw = body.get("excludedShippingMethods")
        if not isinstance(excluded_raw, list) or not all(
            isinstance(item, str) for item in excluded_raw
        ):
            raise ValueError(f"{ctx}: excludedShippingMethods must be a list of strings")
        def_id = cast(DefinitionId, def_key)
        definitions[def_id] = DefinitionRule(
            definition_id=def_id,
            name=name,
            status=status,
            min_days_in_status=min_days,
            complaint_reason=complaint_reason,
            excluded_shipping_methods=frozenset(normalize_method(m) for m in excluded_raw),
        )

    if set(definitions.keys()) != {"A", "B"}:
        raise ValueError(f"{path}: expected both definitions 'A' and 'B'")
    return RulesConfig(definitions=definitions)


def load_orders(path: Path) -> list[Order]:
    """Load orders.json export."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected JSON array")
    orders: list[Order] = []
    for idx, row in enumerate(data):
        if not isinstance(row, dict):
            raise ValueError(f"{path}[{idx}]: expected object")
        ctx = f"{path}[{idx}]"
        orders.append(
            Order(
                order_id=_require_str(row, "orderId", ctx),
                order_number=_optional_str(row, "orderNumber", ctx),
                client=_require_str(row, "client", ctx).strip(),
                carrier=_optional_str(row, "carrier", ctx),
                shipping_method=_require_str(row, "shippingMethod", ctx),
                tracking_number=_optional_str(row, "trackingNumber", ctx),
                tracking_url=_optional_str(row, "trackingUrl", ctx),
                status=_require_str(row, "status", ctx),
                created_at=_optional_str(row, "createdAt", ctx),
                packed_at=_optional_str(row, "packedAt", ctx),
                shipped_at=_optional_str(row, "shippedAt", ctx),
                updated_at=_optional_str(row, "updatedAt", ctx),
            )
        )
    return orders


def load_complaints(path: Path) -> list[Complaint]:
    """Load complaints.json."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected JSON array")
    complaints: list[Complaint] = []
    for idx, row in enumerate(data):
        if not isinstance(row, dict):
            raise ValueError(f"{path}[{idx}]: expected object")
        ctx = f"{path}[{idx}]"
        complaints.append(
            Complaint(
                complaint_id=_require_str(row, "complaintId", ctx),
                order_number=_require_str(row, "orderNumber", ctx),
                client=_require_str(row, "client", ctx).strip(),
                status=_require_str(row, "status", ctx),
                reason=_require_str(row, "reason", ctx),
                reporter=_require_str(row, "reporter", ctx),
                created_at=_require_str(row, "createdAt", ctx),
            )
        )
    return complaints


def load_returns(path: Path) -> list[ReturnRecord]:
    """Load returns.json."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected JSON array")
    records: list[ReturnRecord] = []
    for idx, row in enumerate(data):
        if not isinstance(row, dict):
            raise ValueError(f"{path}[{idx}]: expected object")
        ctx = f"{path}[{idx}]"
        records.append(
            ReturnRecord(
                return_id=_require_str(row, "returnId", ctx),
                order_number=_require_str(row, "orderNumber", ctx),
                status=_require_str(row, "status", ctx),
                created_at=_require_str(row, "createdAt", ctx),
            )
        )
    return records


def load_reporters(path: Path) -> dict[str, str]:
    """Load reporters.csv client -> reporter_email matrix."""
    reporters: dict[str, str] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"client", "reporter_email"}.issubset(reader.fieldnames):
            raise ValueError(f"{path}: expected columns 'client' and 'reporter_email'")
        for row_num, row in enumerate(reader, start=2):
            client = (row.get("client") or "").strip()
            email = (row.get("reporter_email") or "").strip()
            if not client or not email:
                raise ValueError(f"{path}:{row_num}: blank client or reporter_email")
            reporters[client] = email
    return reporters


def load_labels(path: Path) -> list[TrackingLabel]:
    """Load tracking/labels.csv ground-truth labels."""
    labels: list[TrackingLabel] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"file", "carrier", "tracking_number", "expected_state", "note"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError(f"{path}: missing required columns")
        for row_num, row in enumerate(reader, start=2):
            state_str = (row.get("expected_state") or "").strip()
            try:
                expected_state = TrackingState(state_str)
            except ValueError as exc:
                raise ValueError(f"{path}:{row_num}: invalid expected_state {state_str!r}") from exc
            labels.append(
                TrackingLabel(
                    file=(row.get("file") or "").strip(),
                    carrier=(row.get("carrier") or "").strip(),
                    tracking_number=(row.get("tracking_number") or "").strip(),
                    expected_state=expected_state,
                    note=(row.get("note") or "").strip(),
                )
            )
    return labels


def load_tracking_html(tracking_dir: Path) -> dict[str, str]:
    """Load all *.html files keyed by tracking number (filename stem)."""
    pages: dict[str, str] = {}
    for html_path in sorted(tracking_dir.glob("*.html")):
        pages[html_path.stem] = html_path.read_text(encoding="utf-8")
    return pages
