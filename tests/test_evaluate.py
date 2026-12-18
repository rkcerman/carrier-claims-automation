"""Offline evaluation, per-page table, cache-completeness, and threshold-sweep tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from claims.classifier import (
    CachedPredictionsAdapter,
    make_cache_key,
    record_from_prediction,
    save_predictions_cache,
    get_prompt,
)
from claims.cleaner import clean_tracking_html
from claims.evaluate import evaluate_predictions, render_eval_markdown
from claims.loaders import load_labels, load_tracking_html
from claims.models import CacheMissError, Prediction, TrackingState

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "tracking"


def _build_temp_cache(tmp_path: Path, *, drop_last: bool = False, prob_source: str = "native"):
    labels = load_labels(DATA_DIR / "labels.csv")
    pages = load_tracking_html(DATA_DIR)
    prompt = get_prompt("v1")
    model = "test-offline-model"
    entries = {}

    selected = labels[:-1] if drop_last else labels
    for i, lbl in enumerate(selected):
        cleaned = clean_tracking_html(pages[lbl.tracking_number])
        # Introduce 2 intentional errors to exercise all error buckets.
        if i == 0:
            raw_state = TrackingState.DELIVERED  # expected IN_TRANSIT -> expensive suppression
            prob = 0.96
        elif i == 1:
            raw_state = TrackingState.IN_TRANSIT  # expected DELIVERED -> false auto-open at 0.90
            prob = 0.91
        else:
            raw_state = lbl.expected_state
            # i == 8 is PN55100191.html (DELIVERED): 0.88 < 0.90 triggers a safe downgrade to UNKNOWN.
            prob = 0.88 if i == 8 else 0.97
        pred = Prediction(
            raw_state=raw_state,
            probabilities={raw_state.value: prob},
            probability_source=prob_source,  # type: ignore[arg-type]
            model=model,
            input_tokens=500,
            output_tokens=0,
            latency_ms=120.0 + i,
            cost_usd=0.00005,
            created_at="2026-12-18T19:00:00+00:00",
        )
        entries[make_cache_key(cleaned, prompt.sha256, model)] = record_from_prediction(
            lbl.file, cleaned, pred
        )

    cache_path = tmp_path / "preds.json"
    save_predictions_cache(cache_path, prompt=prompt, model=model, entries=entries)
    return cache_path, labels, pages, prompt, model


def test_offline_eval_metrics_per_page_table_and_sweep(tmp_path: Path) -> None:
    cache_path, labels, pages, prompt, model = _build_temp_cache(tmp_path)
    adapter = CachedPredictionsAdapter(cache_path, prompt_sha256=prompt.sha256, model=model)
    report = evaluate_predictions(labels, pages, adapter, prompt_version="v1", threshold=0.90)

    assert report.total_pages == 20
    assert report.raw_correct == 18
    assert len(report.expensive_suppressions) == 1
    assert len(report.false_auto_opens) == 1
    assert len(report.cheap_zero_cost) == 1  # i==2 downgraded at 0.88 < 0.90
    assert [s.threshold for s in report.sweep] == [0.50, 0.70, 0.85, 0.90, 0.95]

    md = render_eval_markdown(report)
    assert "## Per-Page Results" in md
    assert "KV2026100101.html" in md
    assert "DT9100112.html" in md
    assert "policy prior" in md
    assert "Raw 4×4 Confusion Matrix" in md
    # Ensure cache file never leaked raw HTML.
    cache_text = cache_path.read_text(encoding="utf-8")
    assert "<main" not in cache_text
    assert "<svg" not in cache_text


def test_cache_completeness_fails_with_cache_miss_error(tmp_path: Path) -> None:
    cache_path, labels, pages, prompt, model = _build_temp_cache(tmp_path, drop_last=True)
    adapter = CachedPredictionsAdapter(cache_path, prompt_sha256=prompt.sha256, model=model)
    with pytest.raises(CacheMissError):
        evaluate_predictions(labels, pages, adapter, prompt_version="v1")


def test_self_reported_probabilities_mark_sweep_not_meaningful(tmp_path: Path) -> None:
    cache_path, labels, pages, prompt, model = _build_temp_cache(tmp_path, prob_source="self-reported")
    adapter = CachedPredictionsAdapter(cache_path, prompt_sha256=prompt.sha256, model=model)
    report = evaluate_predictions(labels, pages, adapter, prompt_version="v1")
    md = render_eval_markdown(report)
    assert "not meaningful" in md
