"""Command-line run: fetch live data, analyse all stocks, write outputs/*.json.

    python run_desk.py                      # live data, focus HDFC Bank
    python run_desk.py --focus INFY.NS --snapshot
"""
from __future__ import annotations

import argparse
import sys

from argos.data import fundamentals, market, news, official
from argos.data.universe import UNIVERSE
from argos.pipeline import export, run_desk


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--focus", default="HDFCBANK.NS", choices=list(UNIVERSE))
    ap.add_argument("--snapshot", action="store_true", help="use committed data instead of live feeds")
    ap.add_argument("--save-snapshot", action="store_true", help="refresh the committed offline snapshot")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.snapshot:
        import pandas as pd
        close = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
        volume = pd.read_csv(market.VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
        docs = news.load_snapshot() + fundamentals.load_snapshot() + official.load_snapshot()
        srcs = ["yfinance snapshot", "Google News RSS snapshot", "Yahoo Finance key statistics snapshot",
                "Official RSS snapshot (RBI, SEBI, NSE)"]
    else:
        close, volume, ps = market.fetch_prices()
        docs, ns = news.fetch_news(list(UNIVERSE))
        if a.save_snapshot:
            market.save_snapshot(close, volume)
            news.save_snapshot(docs)
            fundamentals.save_snapshot(fundamentals.fetch_stats(list(UNIVERSE)))
        fund, fs = fundamentals.fetch_fundamentals(list(UNIVERSE))
        off, os_ = official.fetch_official(list(UNIVERSE))
        if a.save_snapshot:
            official.save_snapshot(off)
        docs, srcs = docs + fund + off, [ps, ns, fs, os_]
    run = run_desk(close, volume, docs, a.focus, sources=srcs, live_checks=not a.snapshot)
    out = export(run)
    print(f"Run {run.run_id} in {run.seconds}s · engine {run.provider} · cost ₹{run.usage['cost_inr']}")
    for _t, r in sorted(run.reports.items(), key=lambda kv: -kv[1].forecast.probability):
        f = r.forecast
        print(f"  {f.name:28s} P(beat Nifty, 4w) = {f.probability:.0%}  {f.direction:12s} citations {r.citations.accuracy:.0%}")
    print("Portfolio:", {k: f"{v:.1%}" for k, v in run.portfolio.weights.items()}, f"cash {run.portfolio.cash:.1%}")
    print("Wrote", out)


if __name__ == "__main__":
    main()
