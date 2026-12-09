"""Walk-forward calibration backtest of the Confidence Engine (price-only).

What is tested: the *price-derived* part of the forecast, i.e. exactly what
`argos.scoring` produces when it is given no news facts:

    base_rate (shrunk 2y history)  +  3-month momentum  +  1-month reversal
    -> humility shrink (volatility)  -> hard cap [20%, 80%]

News, fundamentals and rate facts are NOT available point-in-time for the past,
so they are left out (an empty fact list). This is a test of the engine's
prior + price signals, not of the full desk.

No look-ahead: for a rebalance date at row i, the real `compute_metrics` is
called on `close.iloc[:i + 1]` / `volume.iloc[:i + 1]` only. The outcome is
read from rows i .. i + horizon and is never fed back into a forecast.
"""

from __future__ import annotations

import math
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from .data.market import compute_metrics
from .data.universe import BENCHMARK, UNIVERSE
from .evidence import EvidenceStore
from .scoring import contributions, probability

HORIZON = 20  # trading days, same as the live forecast
STEP = 20  # rebalance every 20 trading days -> non-overlapping outcome windows per ticker
MIN_HISTORY = 524  # ~2y base-rate lookback + one horizon, so the first base rate is fully formed
BINS = [(0.2, 0.3), (0.3, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 0.8)]
EPS = 1e-6
ABLATIONS = ("p_flat_prior", "p_reversal_only", "p_momentum_only")
COIN_FLIP = 0.5  # the no-skill forecast, and the "no call" probability
BRIER_COIN_FLIP = 0.25  # Brier score of always forecasting 0.5
MIN_WINDOWS_PER_HORIZON = 3
CI_PERCENTILES = [2.5, 97.5]  # 95% confidence interval
N_BOOT = 2000

_EMPTY_STORE = EvidenceStore([])


# --------------------------------------------------------------------------- forecasts


def price_only_forecast(
    ticker: str, close: pd.DataFrame, volume: pd.DataFrame, horizon: int = HORIZON
) -> dict[str, Any]:
    """The engine's probability with no news, from whatever data it is handed (callers slice it).

    Wrapper around the real scoring code: compute_metrics -> contributions(facts=[]) -> probability.
    """
    m = compute_metrics(ticker, close, volume, horizon)
    contribs = contributions(ticker, m, [], _EMPTY_STORE)
    p, steps = probability(m.values["base_rate"], contribs, m.values["vol_ann"])
    # Ablations (diagnostic only, same real probability() code): which ingredient helps or hurts?
    vol = m.values["vol_ann"]
    ablations = {
        "p_flat_prior": probability(COIN_FLIP, contribs, vol)[0],  # momentum + reversal, prior 50%
        "p_reversal_only": probability(COIN_FLIP, [c for c in contribs if "M:rel_20d" in c.cites], vol)[0],
        "p_momentum_only": probability(COIN_FLIP, [c for c in contribs if "M:rel_60d" in c.cites], vol)[0],
    }
    return {
        "p": p,
        **ablations,
        "base_rate": m.values["base_rate"],
        "rel_20d": m.values["rel_20d"],
        "rel_60d": m.values["rel_60d"],
        "vol_ann": m.values["vol_ann"],
        "as_of": m.last_date,
        "steps": [(c.label, c.delta) for c in steps],
    }


def forecast_as_of(
    ticker: str, close: pd.DataFrame, volume: pd.DataFrame, i: int, horizon: int = HORIZON
) -> dict[str, Any]:
    """Forecast at row i using rows 0..i only (the point-in-time guarantee lives here)."""
    return price_only_forecast(ticker, close.iloc[: i + 1], volume.iloc[: i + 1], horizon)


def outcome(ticker: str, close: pd.DataFrame, i: int, horizon: int = HORIZON) -> tuple[float, int] | None:
    """(stock fwd return - Nifty fwd return, beat flag) over rows i -> i + horizon; None if unknown."""
    if i + horizon >= len(close):
        return None
    s0, s1 = close[ticker].iloc[i], close[ticker].iloc[i + horizon]
    b = close[BENCHMARK].ffill()
    b0, b1 = b.iloc[i], b.iloc[i + horizon]
    if any(pd.isna(x) for x in (s0, s1, b0, b1)):
        return None
    rel = float(s1 / s0 - 1) - float(b1 / b0 - 1)
    return rel, int(rel > 0)


def walk_forward(
    close: pd.DataFrame,
    volume: pd.DataFrame,
    tickers: list[str] | None = None,
    horizon: int = HORIZON,
    step: int = STEP,
    min_history: int = MIN_HISTORY,
) -> pd.DataFrame:
    """One row per (rebalance date, ticker) with the point-in-time forecast and realised outcome."""
    tickers = [t for t in (tickers or list(UNIVERSE)) if t in close.columns]
    rows: list[dict[str, Any]] = []
    for i in range(min_history, len(close) - horizon, step):
        for t in tickers:
            if pd.isna(close[t].iloc[i]) or close[t].iloc[: i + 1].notna().sum() < min_history:
                continue
            res = outcome(t, close, i, horizon)
            if res is None:
                continue
            f = forecast_as_of(t, close, volume, i, horizon)
            rows.append(
                {
                    "date": str(close.index[i].date()),
                    "ticker": t,
                    "p": f["p"],
                    **{k: f[k] for k in ABLATIONS},
                    "base_rate": round(f["base_rate"], 4),
                    "rel_20d": round(f["rel_20d"], 4),
                    "rel_60d": round(f["rel_60d"], 4),
                    "vol_ann": round(f["vol_ann"], 4),
                    "fwd_rel": round(res[0], 4),
                    "beat": res[1],
                }
            )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- scoring maths


def brier(p: ArrayLike, y: ArrayLike) -> float:
    """Mean squared error of probabilities against 0/1 outcomes (lower is better)."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(np.mean((p - y) ** 2))


def log_loss(p: ArrayLike, y: ArrayLike) -> float:
    """Cross-entropy; probabilities are clipped so a confident miss costs a lot but not infinity."""
    pa = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    ya = np.asarray(y, float)
    return float(-np.mean(ya * np.log(pa) + (1 - ya) * np.log(1 - pa)))


def skill(score: float, ref: float) -> float:
    """Brier skill score: 1 - score/ref. >0 beats the reference, <0 is worse."""
    return float("nan") if ref == 0 else 1 - score / ref


def hit_rate(p: ArrayLike, y: ArrayLike) -> dict[str, Any]:
    """Share of calls whose direction (p > 0.5 => beat) was right; exact 0.5 calls are excluded."""
    p, y = np.asarray(p, float), np.asarray(y, int)
    called = p != COIN_FLIP
    n = int(called.sum())
    hits = int(((p[called] > COIN_FLIP).astype(int) == y[called]).sum())
    return {"hit_rate": hits / n if n else float("nan"), "n_called": n, "n_no_call": int((~called).sum())}


def reliability(p: ArrayLike, y: ArrayLike, bins: list[tuple[float, float]] = BINS) -> list[dict[str, Any]]:
    """Calibration table: per probability bin, the mean forecast next to the observed beat rate."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    out = []
    for k, (lo, hi) in enumerate(bins):
        last = k == len(bins) - 1
        mask = (p >= lo) & ((p <= hi) if last else (p < hi))
        n = int(mask.sum())
        out.append(
            {
                "bin": f"{lo:.1f}-{hi:.1f}",
                "n": n,
                "mean_p": round(float(p[mask].mean()), 4) if n else None,
                "observed_rate": round(float(y[mask].mean()), 4) if n else None,
            }
        )
    return out


def historical_base_rate(close: pd.DataFrame, ticker: str, i: int, horizon: int = HORIZON) -> float:
    """Raw (unshrunk) expanding share of past windows that beat the Nifty.

    Uses only windows that had fully *ended* by row i. Falls back to 0.5 with too little history.
    """
    s = close[ticker].iloc[: i + 1]
    b = close[BENCHMARK].iloc[: i + 1].ffill()
    wins = ((s.shift(-horizon) / s - 1) > (b.shift(-horizon) / b - 1))[(s.shift(-horizon).notna())]
    return float(wins.mean()) if len(wins) >= MIN_WINDOWS_PER_HORIZON * horizon else COIN_FLIP


def bootstrap_diff(
    p: ArrayLike, ref: ArrayLike, y: ArrayLike, groups: ArrayLike, n_boot: int = N_BOOT, seed: int = 7
) -> dict[str, Any]:
    """Brier(p) - Brier(ref) with a 95% CI from a cluster bootstrap over rebalance dates.

    Resampling whole dates (not single rows) respects the fact that 12 stocks on the same
    date share one market move, so their outcomes are not independent. Negative = engine better.
    """
    pa, refa, ya = (np.asarray(a, float) for a in (p, ref, y))
    loss_diff = (pa - ya) ** 2 - (refa - ya) ** 2
    uniq, inv = np.unique(np.asarray(groups), return_inverse=True)
    g_sum = np.bincount(inv, weights=loss_diff)
    g_n = np.bincount(inv)
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(uniq), size=(n_boot, len(uniq)))
    stats = g_sum[draws].sum(1) / g_n[draws].sum(1)
    lo, hi = np.percentile(stats, CI_PERCENTILES)
    return {
        "diff": float(loss_diff.mean()),
        "ci95": [float(lo), float(hi)],
        "p_engine_worse": float((stats > 0).mean()),
        "n_boot": n_boot,
        "clusters": int(len(uniq)),
    }


def summarize(df: pd.DataFrame, n_boot: int = N_BOOT) -> dict[str, Any]:
    """All headline metrics. `df` is the walk_forward output (optionally with a `hist_rate` column)."""
    y = df["beat"].to_numpy(int)
    p = df["p"].to_numpy(float)
    half = np.full(len(df), COIN_FLIP)
    br = df["base_rate"].to_numpy(float)
    forecasts = {"engine_price_only": p, "always_0.5": half, "ticker_base_rate": br}
    if "hist_rate" in df:
        forecasts["ticker_raw_hist_rate"] = df["hist_rate"].to_numpy(float)
    for k in ABLATIONS:
        if k in df:
            forecasts["ablation_" + k[2:]] = df[k].to_numpy(float)
    scores: dict[str, dict[str, Any]] = {}
    for name, f in forecasts.items():
        b = brier(f, y)
        hr = hit_rate(f, y)
        scores[name] = {
            "brier": round(b, 5),
            "bss_vs_0.5": round(skill(b, brier(half, y)), 4),
            "log_loss": round(log_loss(f, y), 5),
            "hit_rate": round(hr["hit_rate"], 4),
            "n_called": hr["n_called"],
            "n_no_call": hr["n_no_call"],
        }
    scores["engine_price_only"]["bss_vs_ticker_base_rate"] = round(skill(brier(p, y), brier(br, y)), 4)

    def rnd(d: dict[str, Any]) -> dict[str, Any]:
        """Round floats (and lists of floats) for a readable report."""
        return {
            k: (
                round(v, 5)
                if isinstance(v, float)
                else [round(x, 5) for x in v]
                if isinstance(v, list)
                else v
            )
            for k, v in d.items()
        }

    ci_half = rnd(bootstrap_diff(p, half, y, df["date"], n_boot))
    ci_br = rnd(bootstrap_diff(p, br, y, df["date"], n_boot, seed=11))
    return {
        "n_forecasts": int(len(df)),
        "n_dates": int(df["date"].nunique()),
        "n_tickers": int(df["ticker"].nunique()),
        "first_date": df["date"].min(),
        "last_date": df["date"].max(),
        "observed_beat_rate": round(float(y.mean()), 4),
        "mean_p": round(float(p.mean()), 4),
        "p_min": float(p.min()),
        "p_max": float(p.max()),
        "sharpness_mean_abs_edge": round(float(np.abs(p - COIN_FLIP).mean()), 4),
        "scores": scores,
        "brier_diff_engine_minus_0.5": ci_half,
        "brier_diff_engine_minus_base_rate": ci_br,
        "reliability": reliability(p, y),
        "per_ticker": [
            {
                "ticker": t,
                "n": int(len(g)),
                "beat_rate": round(float(g["beat"].mean()), 3),
                "mean_p": round(float(g["p"].mean()), 3),
                "brier_engine": round(brier(g["p"], g["beat"]), 4),
                "brier_0.5": BRIER_COIN_FLIP,
            }
            for t, g in df.groupby("ticker")
        ],
    }


def add_hist_rate(df: pd.DataFrame, close: pd.DataFrame, horizon: int = HORIZON) -> pd.DataFrame:
    """Add each row's point-in-time raw historical beat rate, a simple baseline the engine must beat."""
    pos = {d: k for k, d in enumerate(cast(pd.DatetimeIndex, close.index).strftime("%Y-%m-%d"))}
    df = df.copy()
    df["hist_rate"] = [
        round(historical_base_rate(close, t, pos[d], horizon), 4)
        for d, t in zip(df["date"], df["ticker"], strict=True)
    ]
    return df


def clean(obj: Any) -> Any:
    """JSON-safe (NaN -> None)."""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [clean(v) for v in obj]
    if isinstance(obj, float) and math.isnan(obj):
        return None
    return obj
