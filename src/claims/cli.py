"""CLI entry point: python -m claims verify|run|eval."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from claims.classifier import (
    DEFAULT_MODEL,
    DEFAULT_SYSTEMONE_BASE_URL,
    OPENROUTER_BASE_URL,
    DEFAULT_SYSTEMONE_MODEL,
    CachedPredictionsAdapter,
    GeminiDecision2Adapter,
    SystemOneAdapter,
    TrackingClassifier,
    get_prompt,
    make_cache_key,
    record_from_prediction,
    save_predictions_cache,
)
from claims.cleaner import clean_tracking_html
from claims.engine import evaluate_batch
from claims.evaluate import EvalReport, evaluate_predictions, render_eval_markdown
from claims.loaders import (
    load_complaints,
    load_labels,
    load_orders,
    load_reporters,
    load_returns,
    load_rules,
    load_tracking_html,
)
from claims.models import (
    Action,
    Decision,
    Prediction,
    RolloutMode,
    TrackingLabel,
    VerificationStatus,
)
from claims.rules import DEFAULT_CONFIDENCE_THRESHOLD, validate_threshold

DEFAULT_DATA_DIR = Path("data")
DEFAULT_EVAL_OUT = Path("docs/eval-results.md")


def _default_cache_path(prompt_version: str) -> Path:
    return Path("eval") / f"predictions_{prompt_version}.json"


def _build_live_classifier(
    *,
    provider: str,
    prompt_version: str,
    model: str | None,
    base_url: str,
) -> GeminiDecision2Adapter | SystemOneAdapter:
    prompt = get_prompt(prompt_version)
    if provider == "systemone":
        return SystemOneAdapter(
            prompt=prompt,
            model=model or DEFAULT_SYSTEMONE_MODEL,
            base_url=base_url,
        )
    if provider == "openrouter":
        if not model:
            raise ValueError("--provider openrouter needs --model (e.g. google/gemini-decision-2)")
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY is not set")
        # OpenRouter's decisions endpoint takes the same System One request/response shape.
        return SystemOneAdapter(
            prompt=prompt,
            model=model,
            base_url=OPENROUTER_BASE_URL,
            path="/v1/decisions",
            api_key=api_key,
        )
    if provider == "gemini":
        return GeminiDecision2Adapter(
            prompt=prompt,
            model=model or DEFAULT_MODEL,
        )
    raise ValueError(f"Unknown provider {provider!r}")


def _build_offline_classifier(
    *,
    prompt_version: str,
    predictions_path: Path | None,
    model: str | None,
) -> CachedPredictionsAdapter:
    prompt = get_prompt(prompt_version)
    cache_path = predictions_path or _default_cache_path(prompt_version)
    return CachedPredictionsAdapter(
        cache_path,
        prompt_sha256=prompt.sha256,
        model=model,
    )


def _run_live_and_cache(
    labels: list[TrackingLabel],
    pages: dict[str, str],
    classifier: GeminiDecision2Adapter | SystemOneAdapter,
    target_path: Path,
) -> CachedPredictionsAdapter:
    """Call the live classifier for all 20 labeled pages and persist a cache file."""
    entries: dict[str, dict[str, object]] = {}
    for lbl in labels:
        cleaned = clean_tracking_html(pages[lbl.tracking_number])
        pred = classifier.classify(cleaned)
        key = make_cache_key(cleaned, classifier.prompt_sha256, classifier.model)
        entries[key] = record_from_prediction(lbl.file, cleaned, pred)
    save_predictions_cache(
        target_path,
        prompt=classifier.prompt,
        model=classifier.model,
        entries=entries,
    )
    return CachedPredictionsAdapter(
        target_path,
        prompt_sha256=classifier.prompt_sha256,
        model=classifier.model,
    )


def _summary_counts(decisions: list[Decision]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for d in decisions:
        if d.action == Action.CREATE:
            counts[f"CREATE_{d.definition}_{d.verification.value.lower()}"] += 1
        else:
            counts[d.action.value] += 1
    return counts


def _make_html_verify(pages: dict[str, str], classifier: TrackingClassifier):
    def verify(tracking_number: str) -> Prediction | None:
        html = pages.get(tracking_number)
        if html is None:
            return None
        try:
            cleaned = clean_tracking_html(html)
        except ValueError:
            # Oversized or unreadable HTML degrades this single order to an unverified
            # draft; cache/API schema ValueErrors from classify() still abort loudly.
            return None
        return classifier.classify(cleaned)

    return verify


def _make_label_stub_verify(labels: list[TrackingLabel]):
    label_map = {lbl.tracking_number: lbl.expected_state for lbl in labels}

    def verify(tracking_number: str) -> Prediction | None:
        state = label_map.get(tracking_number)
        if state is None:
            return None
        return Prediction(
            raw_state=state,
            probabilities={state.value: 1.0},
            probability_source="native",
            model="ground-truth-stub",
        )

    return verify


def _cmd_run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    mode = RolloutMode(args.mode)
    threshold = validate_threshold(float(args.threshold))

    rules = load_rules(data_dir / "rules.yaml")
    orders = load_orders(data_dir / "orders.json")
    complaints = load_complaints(data_dir / "complaints.json")
    returns = load_returns(data_dir / "returns.json")
    reporters = load_reporters(data_dir / "reporters.csv")
    labels = load_labels(data_dir / "tracking" / "labels.csv")
    pages = load_tracking_html(data_dir / "tracking")

    predictions_path = Path(args.predictions) if args.predictions else None
    write_cache = Path(args.write_cache) if args.write_cache else None

    if args.live:
        live_clf = _build_live_classifier(
            provider=args.provider,
            prompt_version=args.prompt_version,
            model=args.model,
            base_url=args.base_url,
        )
        if write_cache is not None:
            target = write_cache
        else:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            target = Path("eval") / f"predictions_live_{ts}.json"
        classifier: TrackingClassifier = _run_live_and_cache(labels, pages, live_clf, target)
        print(f"Wrote live predictions cache: {target}")
    else:
        classifier = _build_offline_classifier(
            prompt_version=args.prompt_version,
            predictions_path=predictions_path,
            model=args.model,
        )

    result = evaluate_batch(
        orders,
        complaints,
        returns,
        reporters,
        rules,
        verify=_make_html_verify(pages, classifier),
        mode=mode,
        threshold=threshold,
    )
    gt_result = evaluate_batch(
        orders,
        complaints,
        returns,
        reporters,
        rules,
        verify=_make_label_stub_verify(labels),
        mode=mode,
        threshold=threshold,
    )

    counts = _summary_counts(result.decisions)
    print(f"Run mode={mode.value}, threshold={threshold:.2f}, model={classifier.model}")
    print(
        f"Total input rows: {len(orders)} | Unique decisions: {len(result.decisions)} | "
        f"Deduplicated notices: {len(result.deduplicated_notices)}"
    )
    for notice in result.deduplicated_notices:
        print(f"  [notice] {notice}")

    print("\nSummary tallies:")
    for key in (
        "CREATE_A_unverified",
        "CREATE_B_verified",
        "CREATE_B_unverified",
        "NEEDS_REVIEW",
        "SKIP",
    ):
        print(f"  {key}: {counts.get(key, 0)}")

    print("\nDecisions:")
    for d in result.decisions:
        num = d.order_number or f"<null:{d.order_id[:8]}>"
        extra = ""
        if d.tracking_state is not None:
            extra += f" tracking={d.tracking_state.value}"
        elif d.tracking_unavailable_reason:
            extra += f" tracking=None({d.tracking_unavailable_reason})"
        if d.low_confidence_downgrade:
            extra += " [downgraded]"
        if d.reporter:
            extra += f" reporter={d.reporter}"
        if d.target_claim_status:
            extra += f" target={d.target_claim_status}"
        ver = "" if d.verification == VerificationStatus.NOT_NEEDED else f"/{d.verification.value}"
        print(f"  {num:16s} def={d.definition or '-':1s} {d.action.value}{ver} ({d.reason.value}){extra}")

    # Reconciliation diff vs labels.csv ground truth
    gt_by_id = {d.order_id: d for d in gt_result.decisions}
    diffs = []
    for d in result.decisions:
        gt = gt_by_id[d.order_id]
        if (d.action, d.reason, d.verification) != (gt.action, gt.reason, gt.verification):
            diffs.append((d, gt))

    print(f"\nReconciliation diff vs labels.csv ground truth: {len(diffs)} difference(s)")
    for d, gt in diffs:
        num = d.order_number or f"<null:{d.order_id[:8]}>"
        print(
            f"  {num}: model={d.action.value}/{d.verification.value}({d.reason.value}) "
            f"vs gt={gt.action.value}/{gt.verification.value}({gt.reason.value})"
        )
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    threshold = validate_threshold(float(args.threshold))
    out_path = Path(args.out)

    labels = load_labels(data_dir / "tracking" / "labels.csv")
    pages = load_tracking_html(data_dir / "tracking")

    predictions_path = Path(args.predictions) if args.predictions else None
    write_cache = Path(args.write_cache) if args.write_cache else None

    if args.live:
        live_clf = _build_live_classifier(
            provider=args.provider,
            prompt_version=args.prompt_version,
            model=args.model,
            base_url=args.base_url,
        )
        if write_cache is not None:
            target = write_cache
        else:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            target = Path("eval") / f"predictions_live_{ts}.json"
        classifier: TrackingClassifier = _run_live_and_cache(labels, pages, live_clf, target)
        print(f"Wrote live predictions cache: {target}")
    else:
        classifier = _build_offline_classifier(
            prompt_version=args.prompt_version,
            predictions_path=predictions_path,
            model=args.model,
        )

    comparisons: list[EvalReport] = []
    if not args.live and predictions_path is None:
        prompt = get_prompt(args.prompt_version)
        default_cache = _default_cache_path(args.prompt_version)
        for sib in sorted(default_cache.parent.glob(f"predictions_{args.prompt_version}_*.json")):
            sib_clf = CachedPredictionsAdapter(sib, prompt_sha256=prompt.sha256)
            comparisons.append(
                evaluate_predictions(
                    labels,
                    pages,
                    sib_clf,
                    prompt_version=args.prompt_version,
                    threshold=threshold,
                )
            )

    report = evaluate_predictions(
        labels,
        pages,
        classifier,
        prompt_version=args.prompt_version,
        threshold=threshold,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        render_eval_markdown(report, comparisons=comparisons or None),
        encoding="utf-8",
    )
    print(
        f"Eval complete: {report.raw_correct}/{report.total_pages} raw correct "
        f"| expensive_suppressions={len(report.expensive_suppressions)} "
        f"| false_auto_opens={len(report.false_auto_opens)} "
        f"| cheap_zero_cost={len(report.cheap_zero_cost)} "
        f"| wrote {out_path}"
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    """Offline end-to-end check in one command: tests, then run, then eval."""
    steps = [
        ("pytest", lambda: subprocess.call([sys.executable, "-m", "pytest"])),
        ("claims run", lambda: main(["run"])),
        ("claims eval", lambda: main(["eval"])),
    ]
    for name, step in steps:
        print(f"\n=== {name} ===", flush=True)
        code = step()
        if code != 0:
            print(f"\n{name} failed (exit {code})")
            return code
    print("\nAll checks passed: tests, run and eval.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claims", description="Daily carrier claims automation")
    sub = parser.add_subparsers(dest="command", required=True)

    verify_p = sub.add_parser("verify", help="Run tests, run and eval offline in one go")
    verify_p.set_defaults(func=_cmd_verify)

    run_p = sub.add_parser("run", help="Run the deterministic decision engine on fixtures")
    run_p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    run_p.add_argument("--mode", choices=[m.value for m in RolloutMode], default=RolloutMode.DRY_RUN.value)
    run_p.add_argument("--threshold", type=float, default=DEFAULT_CONFIDENCE_THRESHOLD)
    run_p.add_argument("--prompt-version", default="v1")
    run_p.add_argument("--provider", choices=["systemone", "openrouter", "gemini"], default="systemone")
    run_p.add_argument("--base-url", default=DEFAULT_SYSTEMONE_BASE_URL)
    run_p.add_argument("--model", default=None)
    run_p.add_argument("--predictions", default=None)
    run_p.add_argument("--live", action="store_true")
    run_p.add_argument("--write-cache", default=None)
    run_p.set_defaults(func=_cmd_run)

    eval_p = sub.add_parser("eval", help="Evaluate tracking reader against tracking/labels.csv")
    eval_p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    eval_p.add_argument("--threshold", type=float, default=DEFAULT_CONFIDENCE_THRESHOLD)
    eval_p.add_argument("--prompt-version", default="v1")
    eval_p.add_argument("--provider", choices=["systemone", "openrouter", "gemini"], default="systemone")
    eval_p.add_argument("--base-url", default=DEFAULT_SYSTEMONE_BASE_URL)
    eval_p.add_argument("--model", default=None)
    eval_p.add_argument("--predictions", default=None)
    eval_p.add_argument("--live", action="store_true")
    eval_p.add_argument("--write-cache", default=None)
    eval_p.add_argument("--out", default=str(DEFAULT_EVAL_OUT))
    eval_p.set_defaults(func=_cmd_eval)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
