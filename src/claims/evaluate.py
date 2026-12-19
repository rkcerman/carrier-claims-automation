"""Offline evaluation metrics, cost buckets, Def B threshold sweep, and markdown report."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from claims.classifier import TrackingClassifier
from claims.cleaner import clean_tracking_html
from claims.models import (
    Prediction,
    TrackingLabel,
    TrackingState,
)
from claims.rules import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    SKIP_STATES,
    apply_confidence_gate,
    class_distribution,
    skip_probability,
)

STATES_ORDER: tuple[TrackingState, ...] = (
    TrackingState.DELIVERED,
    TrackingState.IN_TRANSIT,
    TrackingState.RETURNING,
    TrackingState.UNKNOWN,
)
SWEEP_THRESHOLDS: tuple[float, ...] = (0.50, 0.70, 0.85, 0.90, 0.95)
MONTHLY_CANDIDATES_PER_DAY = 50
DAYS_PER_MONTH = 30


@dataclass(frozen=True)
class PageEvalRow:
    file: str
    carrier: str
    tracking_number: str
    expected: TrackingState
    predicted: TrackingState
    effective_def_b: TrackingState
    probability: float | None
    skip_probability: float | None
    probability_source: str
    correct_raw: bool
    low_confidence_downgrade: bool
    verified_in_transit: bool
    latency_ms: float
    cost_usd: float
    bucket: str  # "ok" | "expensive_suppression" | "false_auto_open" | "cheap_zero_cost"
    note: str


@dataclass(frozen=True)
class SweepRow:
    threshold: float
    raw_correct: int
    effective_block_correct: int
    expensive_suppressions: int
    false_auto_opens: int
    downgrades: int
    verified_in_transit_true: int


@dataclass(frozen=True)
class SeparationRow:
    """Threshold-free check: can any cut-off act on the right pages with zero errors?"""

    decision: str
    score: str
    worst_file: str | None  # highest-scoring page that must NOT pass this decision
    worst_expected: str | None
    worst_score: float
    passable: int  # must-pass pages scoring strictly above worst_score
    must_pass: int


@dataclass(frozen=True)
class EvalReport:
    model: str
    prompt_version: str
    threshold: float
    total_pages: int
    raw_correct: int
    probability_source: str
    rows: list[PageEvalRow]
    confusion_matrix: dict[str, dict[str, int]]
    downgrades_by_expected_state: dict[str, int]
    expensive_suppressions: list[PageEvalRow]
    false_auto_opens: list[PageEvalRow]
    cheap_zero_cost: list[PageEvalRow]
    sweep: list[SweepRow]
    separation: list[SeparationRow]
    mean_latency_ms: float
    median_latency_ms: float
    total_cost_usd: float
    mean_cost_per_page_usd: float
    projected_monthly_cost_usd: float


def _classify_error_bucket(
    expected: TrackingState,
    raw_pred: TrackingState,
    effective: TrackingState,
    verified_in_transit: bool,
) -> str:
    if raw_pred == expected and effective == expected:
        return "ok"
    # Expensive suppression: confident DELIVERED/RETURNING on IN_TRANSIT or UNKNOWN -> missed claim.
    if effective in (TrackingState.DELIVERED, TrackingState.RETURNING) and expected in (
        TrackingState.IN_TRANSIT,
        TrackingState.UNKNOWN,
    ):
        return "expensive_suppression"
    # False auto-open: confident wrong IN_TRANSIT -> verified -> open in auto mode.
    if verified_in_transit and expected != TrackingState.IN_TRANSIT:
        return "false_auto_open"
    # Everything else: extra UNKNOWN (harmless draft), DELIVERED<->RETURNING swap, or gated downgrade.
    return "cheap_zero_cost"


def _separation(
    decision: str,
    score: str,
    scored: list[tuple[TrackingLabel, float]],
    should_pass: frozenset[TrackingState],
) -> SeparationRow:
    positives = [(lbl, x) for lbl, x in scored if lbl.expected_state in should_pass]
    negatives = [(lbl, x) for lbl, x in scored if lbl.expected_state not in should_pass]
    worst = max(negatives, key=lambda t: t[1], default=None)
    ceiling = worst[1] if worst else -1.0
    return SeparationRow(
        decision=decision,
        score=score,
        worst_file=worst[0].file if worst else None,
        worst_expected=worst[0].expected_state.value if worst else None,
        worst_score=ceiling,
        passable=sum(1 for _, x in positives if x > ceiling),
        must_pass=len(positives),
    )


def compute_separation(predictions: list[tuple[TrackingLabel, Prediction]]) -> list[SeparationRow]:
    """Per decision: the highest score among pages that must not pass, and how many
    must-pass pages still score above it. Invalid distributions score 0 (fail closed)."""
    skip_scored = [(lbl, skip_probability(pred) or 0.0) for lbl, pred in predictions]
    open_scored = []
    for lbl, pred in predictions:
        probs = class_distribution(pred)
        open_scored.append((lbl, probs[TrackingState.IN_TRANSIT] if probs else 0.0))
    return [
        _separation("skip claim", "P(DELIVERED)+P(RETURNING)", skip_scored, frozenset(SKIP_STATES)),
        _separation(
            "auto-open (Def B)", "P(IN_TRANSIT)", open_scored, frozenset({TrackingState.IN_TRANSIT})
        ),
    ]


def evaluate_predictions(
    labels: list[TrackingLabel],
    pages: dict[str, str],
    classifier: TrackingClassifier,
    *,
    prompt_version: str = "v1",
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> EvalReport:
    """Evaluate a classifier (live or cached) against all rows in labels.csv."""
    missing_pages = [lbl.tracking_number for lbl in labels if lbl.tracking_number not in pages]
    if missing_pages:
        raise ValueError(f"Missing HTML files for labeled tracking numbers: {missing_pages}")

    predictions: list[tuple[TrackingLabel, Prediction]] = []
    for lbl in labels:
        cleaned = clean_tracking_html(pages[lbl.tracking_number])
        pred = classifier.classify(cleaned)
        predictions.append((lbl, pred))

    confusion: dict[str, dict[str, int]] = {
        exp.value: {pred.value: 0 for pred in STATES_ORDER} for exp in STATES_ORDER
    }
    downgrades_by_expected: dict[str, int] = {s.value: 0 for s in STATES_ORDER}

    rows: list[PageEvalRow] = []
    for lbl, pred in predictions:
        effective, downgraded, verified_in_transit = apply_confidence_gate(
            pred, "B", threshold
        )
        confusion[lbl.expected_state.value][pred.raw_state.value] += 1
        if downgraded:
            downgrades_by_expected[lbl.expected_state.value] += 1
        raw_prob = pred.probabilities.get(pred.raw_state.value)
        bucket = _classify_error_bucket(
            lbl.expected_state, pred.raw_state, effective, verified_in_transit
        )
        rows.append(
            PageEvalRow(
                file=lbl.file,
                carrier=lbl.carrier,
                tracking_number=lbl.tracking_number,
                expected=lbl.expected_state,
                predicted=pred.raw_state,
                effective_def_b=effective,
                probability=raw_prob,
                skip_probability=skip_probability(pred),
                probability_source=pred.probability_source,
                correct_raw=(pred.raw_state == lbl.expected_state),
                low_confidence_downgrade=downgraded,
                verified_in_transit=verified_in_transit,
                latency_ms=pred.latency_ms,
                cost_usd=pred.cost_usd,
                bucket=bucket,
                note=lbl.note,
            )
        )

    sweep: list[SweepRow] = []
    for th in SWEEP_THRESHOLDS:
        raw_ok = 0
        eff_block_ok = 0
        exp_sup = 0
        false_open = 0
        dgs = 0
        ver_true = 0
        for lbl, pred in predictions:
            eff, dg, ver_it = apply_confidence_gate(pred, "B", th)
            if pred.raw_state == lbl.expected_state:
                raw_ok += 1
            if eff == lbl.expected_state:
                eff_block_ok += 1
            if dg:
                dgs += 1
            if ver_it and lbl.expected_state == TrackingState.IN_TRANSIT:
                ver_true += 1
            b = _classify_error_bucket(lbl.expected_state, pred.raw_state, eff, ver_it)
            if b == "expensive_suppression":
                exp_sup += 1
            elif b == "false_auto_open":
                false_open += 1
        sweep.append(
            SweepRow(
                threshold=th,
                raw_correct=raw_ok,
                effective_block_correct=eff_block_ok,
                expensive_suppressions=exp_sup,
                false_auto_opens=false_open,
                downgrades=dgs,
                verified_in_transit_true=ver_true,
            )
        )

    latencies = [r.latency_ms for r in rows]
    total_cost = sum(r.cost_usd for r in rows)
    mean_cost = total_cost / len(rows) if rows else 0.0
    projected_monthly = mean_cost * MONTHLY_CANDIDATES_PER_DAY * DAYS_PER_MONTH

    prob_sources = {r.probability_source for r in rows}
    prob_source = "self-reported" if "self-reported" in prob_sources else "native"

    return EvalReport(
        model=classifier.model,
        prompt_version=prompt_version,
        threshold=threshold,
        total_pages=len(rows),
        raw_correct=sum(1 for r in rows if r.correct_raw),
        probability_source=prob_source,
        rows=rows,
        confusion_matrix=confusion,
        downgrades_by_expected_state=downgrades_by_expected,
        expensive_suppressions=[r for r in rows if r.bucket == "expensive_suppression"],
        false_auto_opens=[r for r in rows if r.bucket == "false_auto_open"],
        cheap_zero_cost=[r for r in rows if r.bucket == "cheap_zero_cost"],
        sweep=sweep,
        separation=compute_separation(predictions),
        mean_latency_ms=statistics.mean(latencies) if latencies else 0.0,
        median_latency_ms=statistics.median(latencies) if latencies else 0.0,
        total_cost_usd=total_cost,
        mean_cost_per_page_usd=mean_cost,
        projected_monthly_cost_usd=projected_monthly,
    )


def render_eval_markdown(
    report: EvalReport,
    *,
    comparisons: list[EvalReport] | None = None,
) -> str:
    """Render docs/eval-results.md from an EvalReport (and optional comparison reports)."""
    acc = (report.raw_correct / report.total_pages * 100.0) if report.total_pages else 0.0
    lines: list[str] = [
        "# Tracking Reader Evaluation Results",
        "",
        f"- **Model:** `{report.model}`",
        f"- **Prompt version:** `{report.prompt_version}` (verbatim definitions from `data/README.md`, zero leaked examples from `labels.csv`)",
        f"- **Probability source:** `{report.probability_source}`",
        f"- **Confidence gate threshold (Def B rules):** `{report.threshold:.2f}` *(set from an assumed error-cost ratio, not tuned on `n = {report.total_pages}`; see Score Separation)*",
        f"- **Raw accuracy:** **{report.raw_correct} / {report.total_pages}** ({acc:.1f}%)",
        "",
        "> **Honest evaluation disclosure:** I had inspected all 20 tracking pages before writing `v1`; `v1` uses only the four state definitions from `data/README.md` word for word.",
        "",
        "## Per-Page Results",
        "",
        "`probability` = top-class score; `P(skip)` = P(DELIVERED)+P(RETURNING), the score the skip gate uses.",
        "",
        "| file | carrier | expected | predicted | probability | P(skip) | ✓/✗ | latency_ms | cost_usd |",
        "| --- | --- | --- | --- | ---: | ---: | :---: | ---: | ---: |",
    ]
    for r in report.rows:
        mark = "✓" if r.correct_raw else "✗"
        prob_str = f"{r.probability:.4f}" if r.probability is not None else "n/a"
        skip_str = f"{r.skip_probability:.4f}" if r.skip_probability is not None else "n/a"
        lines.append(
            f"| `{r.file}` | {r.carrier} | `{r.expected.value}` | `{r.predicted.value}` | {prob_str} | {skip_str} | {mark} | {r.latency_ms:.1f} | {r.cost_usd:.6f} |"
        )

    lines.extend(
        [
            "",
            "## Raw 4×4 Confusion Matrix & Post-Gate Downgrades (Def B)",
            "",
            "Rows = expected label (`labels.csv`), Columns = raw model prediction. Rightmost column shows post-gate downgrades at threshold "
            f"`{report.threshold:.2f}`.",
            "",
            "| expected \\ predicted | DELIVERED | IN_TRANSIT | RETURNING | UNKNOWN | post-gate downgrades |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for exp in STATES_ORDER:
        row_counts = report.confusion_matrix[exp.value]
        dg = report.downgrades_by_expected_state[exp.value]
        lines.append(
            f"| `{exp.value}` | {row_counts['DELIVERED']} | {row_counts['IN_TRANSIT']} | {row_counts['RETURNING']} | {row_counts['UNKNOWN']} | {dg} |"
        )

    lines.extend(
        [
            "",
            "## Errors Grouped by Operational Impact",
            "",
            f"- **Expensive suppressions** (confident `DELIVERED`/`RETURNING` on `IN_TRANSIT`/`UNKNOWN` → missed claim): **{len(report.expensive_suppressions)}**",
        ]
    )
    for r in report.expensive_suppressions:
        lines.append(f"  - `{r.file}` ({r.carrier}): expected `{r.expected.value}`, got `{r.predicted.value}` (`p={r.probability}`)")

    lines.append(
        f"- **False auto-opens** (confident wrong `IN_TRANSIT` → verified → `open` in `auto` mode): **{len(report.false_auto_opens)}**"
    )
    for r in report.false_auto_opens:
        lines.append(f"  - `{r.file}` ({r.carrier}): expected `{r.expected.value}`, got `{r.predicted.value}` (`p={r.probability}`)")

    lines.append(
        f"- **Cheap / zero-cost** (extra `UNKNOWN` → harmless draft, `DELIVERED`↔`RETURNING` swap → both skip, or low-confidence downgrade): **{len(report.cheap_zero_cost)}**"
    )
    for r in report.cheap_zero_cost:
        lines.append(f"  - `{r.file}` ({r.carrier}): expected `{r.expected.value}`, raw `{r.predicted.value}`, effective `{r.effective_def_b.value}` (`p={r.probability}`)")

    lines.extend(
        [
            "",
            "## Score Separation (threshold-free)",
            "",
            "For each gate decision: the highest-scoring page that must *not* pass, and how many pages that should pass "
            "score above it. If every should-pass page scores above it, some cut-off acts on all of them with zero errors; "
            "if not, no threshold can fix the model, only a better model or input can. On `n = "
            f"{report.total_pages}` this is a diagnostic, not a calibration.",
            "",
            "| decision | score | highest page that must not pass | its score | should-pass pages above it |",
            "| --- | --- | --- | ---: | ---: |",
        ]
    )
    for sep in report.separation:
        worst = f"`{sep.worst_file}` (`{sep.worst_expected}`)" if sep.worst_file else "none"
        lines.append(
            f"| {sep.decision} | `{sep.score}` | {worst} | {sep.worst_score:.4f} | {sep.passable} / {sep.must_pass} |"
        )

    lines.extend(["", "## Def B Confidence-Threshold Sweep", ""])
    if report.probability_source == "self-reported":
        lines.append(
            "*Note: `probability_source = self-reported` (no native class probabilities), so this threshold sweep is not meaningful.*"
        )
    else:
        lines.extend(
            [
                "Evaluated strictly under **Def B rules** (the 20 pages carry no A/B definition; Def A has no fixture pages). "
                "The threshold comes from error costs, not from this sweep: skip only when `P(skip) ≥ C_miss / (C_miss + C_draft)` "
                "(≈ `0.91` if a missed claim costs ~10× an unneeded draft). The auto-open decision has its own cost ratio "
                "(`C_false_open / (C_false_open + C_draft)`); one shared `0.90` default keeps it simple. Calibrating the scores "
                "per carrier against clerk decisions during the `dry_run` weeks comes before trusting any cut-off.",
                "",
                "| threshold | raw_correct | effective_match | expensive_suppressions | false_auto_opens | downgrades | verified_IN_TRANSIT_true |",
                "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for s in report.sweep:
            lines.append(
                f"| {s.threshold:.2f} | {s.raw_correct} | {s.effective_block_correct} | {s.expensive_suppressions} | {s.false_auto_opens} | {s.downgrades} | {s.verified_in_transit_true} |"
            )

    cost_note = (
        "*A local model has zero marginal API cost; this is not Mailstep's production run rate, "
        "which requires an EU-residency + ZDR contract (see `docs/design.md`).*"
        if report.total_cost_usd == 0.0
        else "*Billed per-call API cost from this evaluation run (OpenRouter → Google AI Studio); "
        "production requires a direct EU-residency + ZDR contract (see `docs/design.md`).*"
    )
    lines.extend(
        [
            "",
            "## Latency & Cost",
            "",
            f"- **Mean latency:** {report.mean_latency_ms:.1f} ms",
            f"- **Median latency:** {report.median_latency_ms:.1f} ms",
            f"- **Total eval cost ({report.total_pages} pages):** ${report.total_cost_usd:.6f}",
            f"- **Mean cost per page:** ${report.mean_cost_per_page_usd:.6f}",
            f"- **Projected monthly API cost for this model ({MONTHLY_CANDIDATES_PER_DAY}/day × {DAYS_PER_MONTH} days = {MONTHLY_CANDIDATES_PER_DAY * DAYS_PER_MONTH} pages):** ${report.projected_monthly_cost_usd:.4f}",
            "",
            cost_note,
        ]
    )

    if comparisons:
        all_reports = [report, *comparisons]
        lines.extend(
            [
                "",
                f"## Model Comparison (`{report.prompt_version}`)",
                "",
                f"All models evaluated offline against the same verbatim `{report.prompt_version}` prompt and `threshold = {report.threshold:.2f}`.",
                "",
                "| model | raw | missed claims | skip separation (ceil) | auto-open separation (ceil) | verified `IN_TRANSIT` | mean latency | cost (20p / 1500/mo) |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for rep in all_reports:
            sep_by_dec = {s.decision: s for s in rep.separation}
            skip_sep = sep_by_dec.get("skip claim")
            open_sep = sep_by_dec.get("auto-open (Def B)")
            skip_cell = (
                f"{skip_sep.passable}/{skip_sep.must_pass} ({skip_sep.worst_score:.4f})"
                if skip_sep
                else "n/a"
            )
            open_cell = (
                f"{open_sep.passable}/{open_sep.must_pass} ({open_sep.worst_score:.4f})"
                if open_sep
                else "n/a"
            )
            ver_true = sum(
                1
                for r in rep.rows
                if r.verified_in_transit and r.expected == TrackingState.IN_TRANSIT
            )
            total_it = sum(1 for r in rep.rows if r.expected == TrackingState.IN_TRANSIT)
            cost_cell = (
                "$0 (local)"
                if rep.total_cost_usd == 0.0
                else f"${rep.total_cost_usd:.4f} / ${rep.projected_monthly_cost_usd:.4f}"
            )
            lines.append(
                f"| `{rep.model}` | {rep.raw_correct}/{rep.total_pages} | {len(rep.expensive_suppressions)} | "
                f"{skip_cell} | {open_cell} | {ver_true}/{total_it} | {rep.mean_latency_ms:.1f} ms | {cost_cell} |"
            )

    lines.append("")
    return "\n".join(lines)
