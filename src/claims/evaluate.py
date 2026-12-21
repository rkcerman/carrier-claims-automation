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
        "# Výsledky evaluácie čítačky trackingu",
        "",
        f"- **Model:** `{report.model}`",
        f"- **Verzia promptu:** `{report.prompt_version}` (doslovné definície z `data/README.md`, žiadne príklady z `labels.csv`)",
        f"- **Zdroj pravdepodobností:** `{report.probability_source}`",
        f"- **Prah istoty (pravidlá Def B):** `{report.threshold:.2f}` *(odvodený z pomeru nákladov chýb, nie naladený na `n = {report.total_pages}`; viď Separácia skóre)*",
        f"- **Surová presnosť:** **{report.raw_correct} / {report.total_pages}** ({acc:.1f} %)",
        "",
        "> **Transparentnosť k evaluácii:** Pred napísaním `v1` som si prezrel všetkých 20 trackingových stránok; `v1` napriek tomu používa výhradne štyri doslovné definície stavov z `data/README.md`.",
        "",
        "## Výsledky po stránkach",
        "",
        "`pravdepodobnosť` = skóre víťaznej triedy; `P(skip)` = P(DELIVERED) + P(RETURNING), skóre pre bránu preskočenia.",
        "",
        "| súbor | dopravca | očakávaný | predikovaný | pravdepodobnosť | P(skip) | ✓/✗ | latencia (ms) | cena (USD) |",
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
            "## Surová 4×4 matica zámen a zníženia po prahovej bráne (Def B)",
            "",
            "Riadky = očakávaný stav (`labels.csv`), stĺpce = surová predikcia modelu. Posledný stĺpec zobrazuje zníženia do `UNKNOWN` po bráne pri prahu "
            f"`{report.threshold:.2f}`.",
            "",
            "| očakávaný \\ predikovaný | DELIVERED | IN_TRANSIT | RETURNING | UNKNOWN | zníženia po bráne |",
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
            "## Chyby podľa prevádzkového dopadu",
            "",
            f"- **Drahé potlačenia** (isté `DELIVERED`/`RETURNING` pri `IN_TRANSIT`/`UNKNOWN` → zmeškaná reklamácia): **{len(report.expensive_suppressions)}**",
        ]
    )
    for r in report.expensive_suppressions:
        lines.append(f"  - `{r.file}` ({r.carrier}): očakávaný `{r.expected.value}`, predikovaný `{r.predicted.value}` (`p={r.probability}`)")

    lines.append(
        f"- **Falošné automatické otvorenia** (isté nesprávne `IN_TRANSIT` → overené → `open` v režime `auto`): **{len(report.false_auto_opens)}**"
    )
    for r in report.false_auto_opens:
        lines.append(f"  - `{r.file}` ({r.carrier}): očakávaný `{r.expected.value}`, predikovaný `{r.predicted.value}` (`p={r.probability}`)")

    lines.append(
        f"- **Lacné / bezdopadové** (`UNKNOWN` navyše → neškodný koncept, zámena `DELIVERED`↔`RETURNING` → obe preskočia, alebo zníženie pri nízkej istote): **{len(report.cheap_zero_cost)}**"
    )
    for r in report.cheap_zero_cost:
        lines.append(f"  - `{r.file}` ({r.carrier}): očakávaný `{r.expected.value}`, surový `{r.predicted.value}`, efektívny `{r.effective_def_b.value}` (`p={r.probability}`)")

    lines.extend(
        [
            "",
            "## Separácia skóre (bez prahu)",
            "",
            "Pre každé rozhodnutie brány: najvyššie skórujúca stránka, ktorá *nesmie* prejsť, a koľko stránok, ktoré prejsť majú, "
            "skóruje nad ňou. Ak všetky prechádzajúce stránky skórujú vyššie, existuje prah s nulou chýb; "
            "inak žiaden prah model nezachráni, pomôže len lepší model alebo vstup. Na `n = "
            f"{report.total_pages}` ide o diagnostiku, nie o kalibráciu.",
            "",
            "| rozhodnutie | skóre | najvyššia stránka, ktorá nesmie prejsť | jej skóre | správne stránky nad ňou |",
            "| --- | --- | --- | ---: | ---: |",
        ]
    )
    decision_labels = {
        "skip claim": "preskočiť reklamáciu",
        "auto-open (Def B)": "auto-otvorenie (Def B)",
    }
    for sep in report.separation:
        worst = f"`{sep.worst_file}` (`{sep.worst_expected}`)" if sep.worst_file else "žiadna"
        label = decision_labels.get(sep.decision, sep.decision)
        lines.append(
            f"| {label} | `{sep.score}` | {worst} | {sep.worst_score:.4f} | {sep.passable} / {sep.must_pass} |"
        )

    lines.extend(["", "## Citlivosť prahu istoty (Def B)", ""])
    if report.probability_source == "self-reported":
        lines.append(
            "*Poznámka: `probability_source = self-reported` (bez natívnych pravdepodobností tried), takže tento prehľad prahov nie je zmysluplný.*"
        )
    else:
        lines.extend(
            [
                "Vyhodnotené striktne podľa **pravidiel Def B** (20 stránok nenesie príznak A/B; Def A nemá testovacie stránky). "
                "Prah vychádza z pomeru ceny chýb, nie z tejto tabuľky: preskočiť iba pri `P(skip) ≥ C_miss / (C_miss + C_draft)` "
                "(cca `0,91`, ak zmeškaná reklamácia stojí cca 10× viac než zbytočný koncept). Automatické otvorenie má vlastný pomer nákladov "
                "(`C_false_open / (C_false_open + C_draft)`); spoločný predvolený prah `0,90` drží konfiguráciu jednoduchú. Kalibrácia skóre "
                "po dopravcoch proti rozhodnutiam tímu počas `dry_run` predchádza akémukoľvek spoliehaniu sa na prah.",
                "",
                "| prah | správne (surové) | zhoda po bráne | drahé potlačenia | falošné auto-open | zníženia | overené `IN_TRANSIT` |",
                "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for s in report.sweep:
            lines.append(
                f"| {s.threshold:.2f} | {s.raw_correct} | {s.effective_block_correct} | {s.expensive_suppressions} | {s.false_auto_opens} | {s.downgrades} | {s.verified_in_transit_true} |"
            )

    cost_note = (
        "*Lokálny model má nulovú marginálnu cenu API; nejde o produkčnú prevádzkovú sadzbu, "
        "produkcia vyžaduje priamu zmluvu s EU data residency a ZDR (viď `docs/design.md`).*"
        if report.total_cost_usd == 0.0
        else "*Skutočne účtovaná cena API z tohto evaluačného behu (OpenRouter → Google AI Studio); "
        "produkcia vyžaduje priamu zmluvu s EU data residency a ZDR (viď `docs/design.md`).*"
    )
    lines.extend(
        [
            "",
            "## Latencia a cena",
            "",
            f"- **Priemerná latencia:** {report.mean_latency_ms:.1f} ms",
            f"- **Mediánová latencia:** {report.median_latency_ms:.1f} ms",
            f"- **Celková cena evaluácie ({report.total_pages} stránok):** ${report.total_cost_usd:.6f}",
            f"- **Priemerná cena za stránku:** ${report.mean_cost_per_page_usd:.6f}",
            f"- **Odhadovaná mesačná cena API ({MONTHLY_CANDIDATES_PER_DAY}/deň × {DAYS_PER_MONTH} dní = {MONTHLY_CANDIDATES_PER_DAY * DAYS_PER_MONTH} stránok):** ${report.projected_monthly_cost_usd:.4f}",
            "",
            cost_note,
        ]
    )

    if comparisons:
        all_reports = [report, *comparisons]
        lines.extend(
            [
                "",
                f"## Porovnanie modelov (`{report.prompt_version}`)",
                "",
                f"Všetky modely vyhodnotené offline na rovnakom doslovnom prompte `{report.prompt_version}` a pri prahu `{report.threshold:.2f}`.",
                "",
                "| model | surová presnosť | zmeškané reklamácie | separácia skip (strop) | separácia auto-open (strop) | overené `IN_TRANSIT` | priem. latencia | cena (20 str. / 1 500/mes.) |",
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
                "$0 (lokálne)"
                if rep.total_cost_usd == 0.0
                else f"${rep.total_cost_usd:.4f} / ${rep.projected_monthly_cost_usd:.4f}"
            )
            lines.append(
                f"| `{rep.model}` | {rep.raw_correct}/{rep.total_pages} | {len(rep.expensive_suppressions)} | "
                f"{skip_cell} | {open_cell} | {ver_true}/{total_it} | {rep.mean_latency_ms:.1f} ms | {cost_cell} |"
            )

    lines.append("")
    return "\n".join(lines)
