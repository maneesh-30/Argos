"""Command-line run: fetch live data, analyse all stocks, write outputs/*.json.

python run_desk.py                      # live data, focus HDFC Bank
python run_desk.py --focus INFY.NS --snapshot
"""

from __future__ import annotations

import argparse
import io
import sys
from typing import cast

import pandas as pd

from argos.data import fundamentals, market, news, official
from argos.data.universe import UNIVERSE
from argos.models import Document
from argos.pipeline import export, run_desk

Inputs = tuple[
    pd.DataFrame, pd.DataFrame, list[Document], list[str]
]  # close, volume, documents, source notes


def _snapshot_inputs() -> Inputs:
    """Committed prices and documents: reproducible and offline."""
    close = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    volume = pd.read_csv(market.VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
    docs = news.load_snapshot() + fundamentals.load_snapshot() + official.load_snapshot()
    srcs = [
        "yfinance snapshot",
        "Google News RSS snapshot",
        "Yahoo Finance key statistics snapshot",
        "Official RSS snapshot (RBI, SEBI, NSE)",
    ]
    return close, volume, docs, srcs


def _live_inputs(save_snapshot: bool) -> Inputs:
    """Live feeds (each with its own snapshot fallback); optionally refresh the committed snapshot."""
    tickers = list(UNIVERSE)
    close, volume, ps = market.fetch_prices()
    docs, ns = news.fetch_news(tickers)
    if save_snapshot:
        market.save_snapshot(close, volume)
        news.save_snapshot(docs)
        fundamentals.save_snapshot(fundamentals.fetch_stats(tickers))
    fund, fs = fundamentals.fetch_fundamentals(tickers)
    off, os_ = official.fetch_official(tickers)
    if save_snapshot:
        official.save_snapshot(off)
    return close, volume, docs + fund + off, [ps, ns, fs, os_]


def main() -> None:
    """Parse arguments, run the desk over every stock, print a summary and write outputs/*.json."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--focus", default="HDFCBANK.NS", choices=list(UNIVERSE))
    ap.add_argument("--snapshot", action="store_true", help="use committed data instead of live feeds")
    ap.add_argument("--save-snapshot", action="store_true", help="refresh the committed offline snapshot")
    a = ap.parse_args()
    cast(io.TextIOWrapper, sys.stdout).reconfigure(encoding="utf-8")
    close, volume, docs, srcs = _snapshot_inputs() if a.snapshot else _live_inputs(a.save_snapshot)
    run = run_desk(close, volume, docs, a.focus, sources=srcs, live_checks=not a.snapshot)
    out = export(run)
    print(f"Run {run.run_id} in {run.seconds}s · engine {run.provider} · cost ₹{run.usage['cost_inr']}")
    for _t, r in sorted(run.reports.items(), key=lambda kv: -kv[1].forecast.probability):
        f = r.forecast
        print(
            f"  {f.name:28s} P(beat Nifty, 4w) = {f.probability:.0%}  {f.direction:12s} citations {r.citations.accuracy:.0%}"
        )
    print(
        "Portfolio:",
        {k: f"{v:.1%}" for k, v in run.portfolio.weights.items()},
        f"cash {run.portfolio.cash:.1%}",
    )
    print("Wrote", out)


if __name__ == "__main__":
    main()
