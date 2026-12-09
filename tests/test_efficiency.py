"""Loose performance guards. Bounds are generous (CI runners are slow and noisy); they catch an
accidental O(n^2) or a network call sneaking into the offline path, not small regressions.
See docs/EFFICIENCY.md and scripts/bench.py for the measured numbers."""
import time

from argos.data.market import compute_metrics
from argos.data.universe import UNIVERSE
from argos.guard import hype
from argos.pipeline import run_desk


def test_offline_desk_finishes_quickly(prices, snapshot_news):
    close, volume = prices
    t0 = time.perf_counter()
    run = run_desk(close, volume, snapshot_news, "HDFCBANK.NS")
    elapsed = time.perf_counter() - t0
    assert len(run.reports) == len([t for t in UNIVERSE if t in close])
    assert elapsed < 10.0, f"offline desk took {elapsed:.2f}s (measured 0.08-0.2s; see docs/EFFICIENCY.md)"
    assert run.usage["llm_calls"] == 0   # offline path never calls a model


def test_metrics_for_whole_universe_are_fast(prices):
    close, volume = prices
    t0 = time.perf_counter()
    metrics = [compute_metrics(t, close, volume) for t in UNIVERSE if t in close]
    assert time.perf_counter() - t0 < 3.0
    assert all(0.0 <= m.values["base_rate"] <= 1.0 for m in metrics)


def test_cluster_detection_shingles_each_text_once(monkeypatch):
    """coordinated_clusters is pairwise over documents; shingling must stay O(n), not O(n^2)."""
    calls = 0
    real = hype._shingles

    def counting(text: str, k: int = 4) -> frozenset[str]:
        nonlocal calls
        calls += 1
        return real(text, k)

    monkeypatch.setattr(hype, "_shingles", counting)
    base = "Huge order win announced, shares to double soon, buy before the operator moves the price"
    items = [(f"d{i}", base + f" variant {i}") for i in range(40)] + [(f"x{i}", f"unrelated text number {i} " * 3)
                                                                       for i in range(40)]
    clusters = hype.coordinated_clusters(items)
    assert calls == len(items)
    assert len(clusters) == 1 and len(clusters[0]) == 40


def test_cluster_detection_scales(snapshot_news):
    items = [(d.id, d.text) for d in snapshot_news] * 3   # ~300 texts, ~45K pairs
    items = [(f"{i}-{d}", t) for i, (d, t) in enumerate(items)]
    t0 = time.perf_counter()
    hype.coordinated_clusters(items)
    assert time.perf_counter() - t0 < 5.0
