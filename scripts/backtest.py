"""Walk-forward calibration backtest of the price-only Confidence Engine.

    .venv/Scripts/python scripts/backtest.py            # committed price snapshot (deterministic)
    .venv/Scripts/python scripts/backtest.py --live     # fresh yfinance prices (falls back to snapshot)

Writes reports/calibration.json, reports/backtest_forecasts.csv and reports/reliability.html.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argos.backtest import HORIZON, MIN_HISTORY, STEP, add_hist_rate, clean, summarize, walk_forward  # noqa: E402
from argos.data import market  # noqa: E402

CAVEATS = [
    "Price-only: news, fundamentals and rate facts are not available point-in-time historically, so the "
    "backtest scores the engine with an empty fact list (base rate + momentum + reversal + humility + cap).",
    "Survivorship: a fixed 12-stock universe of today's large caps, chosen with hindsight.",
    "Dependence: the 12 stocks on one date share a market move; the CI resamples whole dates to respect this. "
    "Each ticker's 20-day outcome windows do not overlap (step = horizon), but the 2y base-rate input uses "
    "overlapping windows.",
    "Small sample: a few dozen independent dates; differences of ~0.001-0.003 in Brier are within noise.",
]


def reliability_chart(summary: dict[str, Any], path: Path) -> Path | None:
    """Interactive reliability diagram with a forecast-count histogram; None if plotly is not installed."""
    try:
        import plotly.graph_objects as go
        from plotly.subplots import make_subplots
    except ImportError:
        return None
    rel = [r for r in summary["reliability"] if r["n"]]
    fig = make_subplots(rows=2, cols=1, row_heights=[0.72, 0.28], shared_xaxes=True, vertical_spacing=0.06)
    fig.add_trace(
        go.Scatter(
            x=[0.2, 0.8],
            y=[0.2, 0.8],
            mode="lines",
            name="Perfect calibration",
            line={"dash": "dash", "color": "#999"},
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=[r["mean_p"] for r in rel],
            y=[r["observed_rate"] for r in rel],
            mode="lines+markers+text",
            name="Argos (price-only)",
            text=[f"n={r['n']}" for r in rel],
            textposition="top left",
            marker={"size": 10, "color": "#2a6fdb"},
        ),
        row=1,
        col=1,
    )
    fig.add_hline(
        y=summary["observed_beat_rate"],
        line={"dash": "dot", "color": "#c47a00"},
        annotation_text="overall beat rate",
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=[r["mean_p"] for r in rel],
            y=[r["n"] for r in rel],
            width=0.06,
            name="forecasts per bin",
            marker={"color": "#9bb7e8"},
        ),
        row=2,
        col=1,
    )
    s = summary["scores"]
    ci = summary["brier_diff_engine_minus_0.5"]["ci95"]
    fig.update_layout(
        title=(
            f"Reliability, walk-forward {summary['first_date']} to {summary['last_date']} "
            f"(n={summary['n_forecasts']})<br><sup>Brier engine {s['engine_price_only']['brier']:.4f} vs "
            f"0.5 {s['always_0.5']['brier']:.4f} vs base rate {s['ticker_base_rate']['brier']:.4f}; "
            f"diff vs 0.5 95% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]</sup>"
        ),
        template="plotly_white",
        height=640,
        width=760,
        legend={"orientation": "h", "y": -0.12},
    )
    fig.update_xaxes(title_text="Forecast probability (bin mean)", range=[0.15, 0.85], row=2, col=1)
    fig.update_yaxes(title_text="Observed share that beat Nifty", range=[0, 1], row=1, col=1)
    fig.update_yaxes(title_text="count", row=2, col=1)
    fig.write_html(path, include_plotlyjs="cdn")
    return path


def _load_prices(live: bool) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """(close, volume, source note): the committed snapshot by default, so results are reproducible."""
    if live:
        return market.fetch_prices()
    close = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    volume = pd.read_csv(market.VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
    return close, volume, f"committed snapshot snapshots/prices.csv (last bar {close.index[-1].date()})"


def _print_summary(summary: dict[str, Any], out_dir: Path, chart: Path | None) -> None:
    """Console report: sample, score table, Brier differences with CIs and the reliability bins."""
    s = summary["scores"]
    print(
        f"Walk-forward {summary['first_date']} .. {summary['last_date']}: {summary['n_forecasts']} forecasts, "
        f"{summary['n_dates']} dates x {summary['n_tickers']} tickers; observed beat rate "
        f"{summary['observed_beat_rate']:.3f}; forecasts span {summary['p_min']:.3f}-{summary['p_max']:.3f}"
    )
    print(f"{'model':24s} {'Brier':>8s} {'BSS(0.5)':>9s} {'logloss':>8s} {'hit':>6s}")
    for k, v in s.items():
        print(f"{k:24s} {v['brier']:8.4f} {v['bss_vs_0.5']:+9.4f} {v['log_loss']:8.4f} {v['hit_rate']:6.3f}")
    for name in ("brier_diff_engine_minus_0.5", "brier_diff_engine_minus_base_rate"):
        d = summary[name]
        print(
            f"{name}: {d['diff']:+.5f}  95% CI [{d['ci95'][0]:+.5f}, {d['ci95'][1]:+.5f}]  "
            f"P(engine worse) {d['p_engine_worse']:.2f}"
        )
    print("Reliability:")
    for r in summary["reliability"]:
        print(f"  {r['bin']}: n={r['n']:4d}  mean_p={r['mean_p']}  observed={r['observed_rate']}")
    print(
        f"Wrote {out_dir / 'calibration.json'}"
        + (f" and {chart}" if chart else " (no plotly: chart skipped)")
    )


def main() -> None:
    """Run the walk-forward backtest and write the calibration report, forecasts CSV and chart."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="fetch fresh prices via yfinance")
    ap.add_argument("--step", type=int, default=STEP, help="rebalance spacing in trading days (default 20)")
    ap.add_argument("--boot", type=int, default=5000, help="bootstrap resamples")
    ap.add_argument("--out", type=Path, default=ROOT / "reports")
    a = ap.parse_args()

    close, volume, src = _load_prices(a.live)

    df = add_hist_rate(walk_forward(close, volume, step=a.step), close)
    summary = summarize(df, n_boot=a.boot)
    a.out.mkdir(parents=True, exist_ok=True)
    out = {
        "meta": {
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "price_source": src,
            "horizon_trading_days": HORIZON,
            "rebalance_step": a.step,
            "min_history_rows": MIN_HISTORY,
            "forecast": "argos.scoring.contributions(facts=[]) -> probability(); metrics from "
            "argos.data.market.compute_metrics on data up to the rebalance date only",
            "baselines": {
                "always_0.5": "constant 50%",
                "ticker_base_rate": "the engine's own shrunk 2y per-ticker base rate (its prior)",
                "ticker_raw_hist_rate": "raw expanding share of completed past windows that beat",
                "ablation_*": "diagnostic: real probability() with a 50% prior and a subset of contributions",
            },
            "caveats": CAVEATS,
        },
        "summary": summary,
    }
    (a.out / "calibration.json").write_text(json.dumps(clean(out), indent=1), encoding="utf-8")
    df.to_csv(a.out / "backtest_forecasts.csv", index=False)
    chart = reliability_chart(summary, a.out / "reliability.html")
    _print_summary(summary, a.out, chart)


if __name__ == "__main__":
    main()
