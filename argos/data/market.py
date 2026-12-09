"""Live market data (yfinance) and the deterministic Calculator Room.

Every number an agent may quote is computed here, in plain Python, and given a
metric id (e.g. "M:ret_20d"). The LLM never does arithmetic, so it cannot
hallucinate a number.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .universe import BENCHMARK, UNIVERSE

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "snapshots" / "prices.csv"
VOLUME_SNAPSHOT = ROOT / "snapshots" / "volumes.csv"


def fetch_prices(period: str = "7y", use_snapshot_on_fail: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Return (close, volume, source_note). Falls back to the committed snapshot offline."""
    tickers = list(UNIVERSE) + [BENCHMARK]
    try:
        import yfinance as yf
        raw = yf.download(tickers, period=period, auto_adjust=True, progress=False, threads=True)
        close = raw["Close"].dropna(how="all")
        volume = raw["Volume"].dropna(how="all")
        if close.empty or close.shape[1] < len(tickers) // 2:
            raise RuntimeError("yfinance returned too little data")
        return close, volume, f"yfinance live (fetched, last bar {close.index[-1].date()})"
    except Exception as exc:  # network down, rate limit, etc.
        if not use_snapshot_on_fail or not SNAPSHOT.exists():
            raise
        log.warning("Live prices unavailable (%s); using committed snapshot", exc)
        close = pd.read_csv(SNAPSHOT, index_col=0, parse_dates=True)
        volume = pd.read_csv(VOLUME_SNAPSHOT, index_col=0, parse_dates=True)
        return close, volume, f"yfinance snapshot (offline fallback, last bar {close.index[-1].date()})"


def save_snapshot(close: pd.DataFrame, volume: pd.DataFrame) -> None:
    SNAPSHOT.parent.mkdir(exist_ok=True)
    close.round(4).to_csv(SNAPSHOT)
    volume.to_csv(VOLUME_SNAPSHOT)


@dataclass
class Metrics:
    ticker: str
    last_price: float
    last_date: str
    values: dict[str, float]          # metric id -> value
    labels: dict[str, str]            # metric id -> plain-English description

    def cite(self, key: str) -> str:
        return f"M:{key}"

    def describe(self, key: str) -> str:
        v = self.values[key]
        return f"{self.labels[key]}: {fmt_metric(key, v)}"


def fmt_metric(key: str, v: float) -> str:
    if key in {"vol_ann", "ret_1d", "ret_5d", "ret_20d", "ret_60d", "rel_20d", "rel_60d", "drawdown", "max_dd_1y"}:
        return f"{v*100:+.1f}%" if key not in {"vol_ann", "max_dd_1y", "drawdown"} else f"{v*100:.1f}%"
    if key == "volume_z":
        return f"{v:+.1f} sd"
    if key == "base_rate":
        return f"{v*100:.0f}%"
    return f"{v:.2f}"


def compute_metrics(ticker: str, close: pd.DataFrame, volume: pd.DataFrame, horizon: int = 20) -> Metrics:
    s = close[ticker].dropna()
    b = close[BENCHMARK].reindex(s.index).ffill()
    r = s.pct_change().dropna()

    def ret(n: int, series: pd.Series = s) -> float:
        return float(series.iloc[-1] / series.iloc[-1 - n] - 1) if len(series) > n else 0.0

    one_year = s.iloc[-252:]
    peak = one_year.cummax()
    dd_series = one_year / peak - 1

    v = volume[ticker].reindex(s.index).fillna(0)
    v_recent = float(v.iloc[-3:].mean())
    v_hist = v.iloc[-63:-3]
    volume_z = float((v_recent - v_hist.mean()) / (v_hist.std() + 1e-9)) if len(v_hist) > 10 else 0.0

    values = {
        "ret_1d": ret(1),
        "ret_5d": ret(5),
        "ret_20d": ret(20),
        "ret_60d": ret(60),
        "rel_20d": ret(20) - ret(20, b),
        "rel_60d": ret(60) - ret(60, b),
        "vol_ann": float(r.iloc[-252:].std() * np.sqrt(252)),
        "drawdown": float(dd_series.iloc[-1]),
        "max_dd_1y": float(dd_series.min()),
        "volume_z": volume_z,
        "base_rate": base_rate(s, b, horizon),
    }
    labels = {
        "ret_1d": "1-day price change",
        "ret_5d": "1-week price change",
        "ret_20d": "1-month price change",
        "ret_60d": "3-month price change",
        "rel_20d": "1-month return vs Nifty 50",
        "rel_60d": "3-month return vs Nifty 50",
        "vol_ann": "Annualised volatility (1y)",
        "drawdown": "Distance below 1-year high",
        "max_dd_1y": "Worst fall from peak in the last year",
        "volume_z": "Trading volume in the last 3 days vs normal",
        "base_rate": f"Historical share of {horizon}-day windows (2y) where it beat the Nifty",
    }
    return Metrics(ticker, float(s.iloc[-1]), str(s.index[-1].date()), values, labels)


def base_rate(s: pd.Series, b: pd.Series, horizon: int = 20, lookback: int = 504) -> float:
    """Share of rolling `horizon`-day windows over ~2 years in which the stock beat the
    index, shrunk toward 50% (we have few independent windows, so we don't trust it fully)."""
    s, b = s.iloc[-lookback:], b.iloc[-lookback:]
    fwd_s = s.shift(-horizon) / s - 1
    fwd_b = b.shift(-horizon) / b - 1
    wins = (fwd_s > fwd_b).dropna()
    if len(wins) < horizon * 3:
        return 0.5
    raw = float(wins.mean())
    independent = len(wins) / horizon            # ~25 non-overlapping windows
    k = 20.0                                     # prior strength toward 50%
    return (raw * independent + 0.5 * k) / (independent + k)


def market_reaction(m: Metrics) -> dict[str, float | bool]:
    """Did the market react as if something big happened? Used to check severe claims."""
    daily_sigma = m.values["vol_ann"] / np.sqrt(252)
    move = min(m.values["ret_1d"], m.values["ret_5d"] / np.sqrt(5))
    z = move / (daily_sigma + 1e-9)
    return {
        "price_z": float(z),
        "volume_z": m.values["volume_z"],
        "stress_seen": bool(z < -2.0 or m.values["volume_z"] > 2.5),
    }
