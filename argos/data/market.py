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

TRADING_DAYS = 252            # one year of daily bars
VOLUME_RECENT_DAYS = 3        # "recent" trading volume window
VOLUME_HISTORY_DAYS = 63      # ~3 months of normal volume to compare against
MIN_VOLUME_HISTORY = 10       # fewer bars than this and the volume z-score is not meaningful
BASE_RATE_LOOKBACK = 504      # ~2 years of daily bars
BASE_RATE_PRIOR = 0.5         # coin flip: the base rate is shrunk toward this
BASE_RATE_PRIOR_STRENGTH = 20.0
MIN_WINDOWS_PER_HORIZON = 3   # need at least this many horizons of history to trust the base rate
PRICE_STRESS_Z = -2.0         # a fall this many daily sigmas below zero counts as a market reaction
VOLUME_STRESS_Z = 2.5         # so does volume this many sd above normal
_EPS = 1e-9                   # avoids division by zero for flat series
PERCENT_KEYS = {"vol_ann", "ret_1d", "ret_5d", "ret_20d", "ret_60d", "rel_20d", "rel_60d", "drawdown", "max_dd_1y"}
UNSIGNED_PERCENT_KEYS = {"vol_ann", "max_dd_1y", "drawdown"}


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
    """Commit today's prices and volumes so the desk can run offline."""
    SNAPSHOT.parent.mkdir(exist_ok=True)
    close.round(4).to_csv(SNAPSHOT)
    volume.to_csv(VOLUME_SNAPSHOT)


@dataclass
class Metrics:
    """Every number an agent may quote for one stock, keyed by metric id, with plain-English labels."""

    ticker: str
    last_price: float
    last_date: str
    values: dict[str, float]          # metric id -> value
    labels: dict[str, str]            # metric id -> plain-English description

    def cite(self, key: str) -> str:
        """Citation id agents must attach to a quoted metric."""
        return f"M:{key}"

    def describe(self, key: str) -> str:
        """Label and formatted value, e.g. "1-month price change: +3.2%"."""
        v = self.values[key]
        return f"{self.labels[key]}: {fmt_metric(key, v)}"


def fmt_metric(key: str, v: float) -> str:
    """Format a metric for display: signed percent for returns, unsigned for risk, sd for z-scores."""
    if key in PERCENT_KEYS:
        return f"{v*100:+.1f}%" if key not in UNSIGNED_PERCENT_KEYS else f"{v*100:.1f}%"
    if key == "volume_z":
        return f"{v:+.1f} sd"
    if key == "base_rate":
        return f"{v*100:.0f}%"
    return f"{v:.2f}"


def compute_metrics(ticker: str, close: pd.DataFrame, volume: pd.DataFrame, horizon: int = 20) -> Metrics:
    """The Calculator Room: returns, relative returns, risk, volume anomaly and base rate for one stock."""
    s = close[ticker].dropna()
    b = close[BENCHMARK].reindex(s.index).ffill()
    r = s.pct_change().dropna()

    def ret(n: int, series: pd.Series = s) -> float:
        """Return over the last n bars (0 if the history is too short)."""
        return float(series.iloc[-1] / series.iloc[-1 - n] - 1) if len(series) > n else 0.0

    one_year = s.iloc[-TRADING_DAYS:]
    peak = one_year.cummax()
    dd_series = one_year / peak - 1

    v = volume[ticker].reindex(s.index).fillna(0)
    v_recent = float(v.iloc[-VOLUME_RECENT_DAYS:].mean())
    v_hist = v.iloc[-VOLUME_HISTORY_DAYS:-VOLUME_RECENT_DAYS]
    volume_z = (float((v_recent - v_hist.mean()) / (v_hist.std() + _EPS))
                if len(v_hist) > MIN_VOLUME_HISTORY else 0.0)

    values = {
        "ret_1d": ret(1),
        "ret_5d": ret(5),
        "ret_20d": ret(20),
        "ret_60d": ret(60),
        "rel_20d": ret(20) - ret(20, b),
        "rel_60d": ret(60) - ret(60, b),
        "vol_ann": float(r.iloc[-TRADING_DAYS:].std() * np.sqrt(TRADING_DAYS)),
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


def base_rate(s: pd.Series, b: pd.Series, horizon: int = 20, lookback: int = BASE_RATE_LOOKBACK) -> float:
    """Share of rolling `horizon`-day windows over ~2 years in which the stock beat the index.

    Shrunk toward 50% because there are few independent windows, so we don't trust it fully.
    """
    s, b = s.iloc[-lookback:], b.iloc[-lookback:]
    fwd_s = s.shift(-horizon) / s - 1
    fwd_b = b.shift(-horizon) / b - 1
    wins = (fwd_s > fwd_b).dropna()
    if len(wins) < horizon * MIN_WINDOWS_PER_HORIZON:
        return BASE_RATE_PRIOR
    raw = float(wins.mean())
    independent = len(wins) / horizon            # ~25 non-overlapping windows
    k = BASE_RATE_PRIOR_STRENGTH                 # prior strength toward 50%
    return (raw * independent + BASE_RATE_PRIOR * k) / (independent + k)


def market_reaction(m: Metrics) -> dict[str, float | bool]:
    """Did the market react as if something big happened? Used to check severe claims."""
    daily_sigma = m.values["vol_ann"] / np.sqrt(TRADING_DAYS)
    move = min(m.values["ret_1d"], m.values["ret_5d"] / np.sqrt(5))
    z = move / (daily_sigma + _EPS)
    return {
        "price_z": float(z),
        "volume_z": m.values["volume_z"],
        "stress_seen": bool(z < PRICE_STRESS_Z or m.values["volume_z"] > VOLUME_STRESS_Z),
    }
