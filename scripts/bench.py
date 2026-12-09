"""Benchmark the offline desk end to end on the committed snapshots.

    python scripts/bench.py            # median of 5 runs + per-stage breakdown
    python scripts/bench.py --runs 9 --profile

Offline only: the LLM provider is forced to "offline" so timings measure Argos's own code
(no network, no API quota). Per-stage timings re-run the same functions `run_desk` calls,
in the same order, so they add up to roughly the end-to-end figure.
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

os.environ["ARGOS_LLM_PROVIDER"] = "offline"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from argos.data import fundamentals, market, news  # noqa: E402
from argos.data.market import compute_metrics  # noqa: E402
from argos.data.universe import UNIVERSE  # noqa: E402
from argos.evidence import EvidenceStore  # noqa: E402
from argos.guard import gate  # noqa: E402
from argos.llm import LLM  # noqa: E402
from argos.models import Document  # noqa: E402
from argos.pipeline import analyse_stock, run_desk  # noqa: E402
from argos.portfolio import build  # noqa: E402
from argos.reader import read  # noqa: E402

FOCUS = "HDFCBANK.NS"


def load_snapshots() -> tuple[pd.DataFrame, pd.DataFrame, list[Document]]:
    """The committed inputs, so every benchmark run does identical work."""
    close = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    volume = pd.read_csv(market.VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
    return close, volume, news.load_snapshot() + fundamentals.load_snapshot()


def timed(fn: Callable[[], Any]) -> tuple[Any, float]:
    """(result, wall-clock seconds) of one call, using the high-resolution counter."""
    t0 = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t0


def stage_times(close: pd.DataFrame, volume: pd.DataFrame, docs: list[Document]) -> dict[str, float]:
    """One pass through the desk's stages, timed separately (mirrors argos.pipeline.run_desk)."""
    llm = LLM("offline")
    t: dict[str, float] = {}
    metrics, t["Calculator (metrics, 12 stocks)"] = timed(
        lambda: {tk: compute_metrics(tk, close, volume) for tk in UNIVERSE if tk in close})
    verdicts, t["Security Gate"] = timed(lambda: gate.judge(docs, metrics))
    store, t["Mailroom (chunking)"] = timed(lambda: EvidenceStore(docs))
    facts, t["Reader (fact extraction)"] = timed(lambda: read(store, verdicts, llm, FOCUS))
    reports, t["Debate + Judge (12 stocks)"] = timed(
        lambda: {tk: analyse_stock(tk, metrics[tk], facts, store, verdicts, llm) for tk in metrics})
    _, t["Risk Manager (portfolio)"] = timed(lambda: build(
        {tk: r.forecast for tk, r in reports.items()}, close, {tk: m.values["vol_ann"] for tk, m in metrics.items()}))
    return t


def main() -> None:
    """Print median end-to-end and per-stage timings, optionally a cProfile of one run."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--profile", action="store_true", help="print the top cProfile entries for one run")
    a = ap.parse_args()

    (close, volume, docs), load_s = timed(load_snapshots)
    run_desk(close, volume, docs, FOCUS)  # warm-up: imports, regex cache, pandas internals

    e2e = [timed(lambda: run_desk(close, volume, docs, FOCUS))[1] for _ in range(a.runs)]
    per_stage = [stage_times(close, volume, docs) for _ in range(a.runs)]
    stages = {k: statistics.median(s[k] for s in per_stage) for k in per_stage[0]}

    print(f"Argos offline desk benchmark: {len(docs)} documents, {close.shape[1]} price series x {len(close)} days, "
          f"median of {a.runs} runs")
    print(f"{'stage':36s} {'median ms':>10s} {'share':>7s}")
    total = sum(stages.values())
    for k, v in stages.items():
        print(f"{k:36s} {v * 1000:10.1f} {v / total:7.0%}")
    print(f"{'-' * 55}")
    print(f"{'sum of stages':36s} {total * 1000:10.1f}")
    print(f"{'run_desk end to end (median)':36s} {statistics.median(e2e) * 1000:10.1f}   "
          f"min {min(e2e) * 1000:.1f}  max {max(e2e) * 1000:.1f}")
    print(f"{'snapshot load (CSV + JSON, once)':36s} {load_s * 1000:10.1f}")

    if a.profile:
        import cProfile
        import pstats
        pr = cProfile.Profile()
        pr.runcall(run_desk, close, volume, docs, FOCUS)
        pstats.Stats(pr).sort_stats("cumulative").print_stats(20)


if __name__ == "__main__":
    main()
