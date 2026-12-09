"""The Risk Manager: a long-only paper portfolio with hard limits and stress tests.

Limits (all enforced in code, all shown to the user):
  * max 15% in any one stock
  * max 30% in any one sector
  * at least 10% cash
  * if the 1-year historical max drawdown of the proposed mix exceeds 15%, exposure is scaled down
  * only stocks with P(beat Nifty) >= 50% are held, tilted toward higher edge per unit of risk; no edge -> stay in cash
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .data.universe import BENCHMARK, sector_of, name_of
from .models import Forecast

LIMITS = {"max_position": 0.15, "max_sector": 0.30, "min_cash": 0.10, "max_drawdown": 0.15, "min_prob": 0.50}

HISTORICAL_SCENARIOS = [
    ("COVID crash (Feb-Mar 2020)", "2020-02-19", "2020-03-23"),
    ("RBI surprise 40 bps hike (May 2022)", "2022-05-03", "2022-05-12"),
    ("2022 rate-hike cycle (Apr-Jun 2022)", "2022-04-29", "2022-06-17"),
    ("Post-election shock (Jun 2024)", "2024-06-03", "2024-06-04"),
]
# Hypothetical +50 bps RBI hike: assumed sector moves (market -2% plus sector tilt).
HYPOTHETICAL_HIKE = {"Banks": -0.03, "NBFC": -0.06, "Realty": -0.08, "Auto": -0.04, "IT": -0.01,
                     "FMCG": -0.015, "Pharma": -0.01, "Energy": -0.025}


@dataclass
class Portfolio:
    weights: dict[str, float]
    cash: float
    notes: list[str] = field(default_factory=list)
    risk: dict[str, float] = field(default_factory=dict)
    stress: list[dict] = field(default_factory=list)
    capital: float = 1_000_000.0

    def table(self, close: pd.DataFrame) -> pd.DataFrame:
        rows = []
        for t, w in sorted(self.weights.items(), key=lambda kv: -kv[1]):
            px = float(close[t].dropna().iloc[-1])
            rupees = w * self.capital
            rows.append({"Stock": name_of(t), "Ticker": t, "Sector": sector_of(t), "Weight": w,
                         "Paper ₹": round(rupees), "Shares": int(rupees // px), "Price ₹": round(px, 2)})
        rows.append({"Stock": "Cash", "Ticker": "-", "Sector": "-", "Weight": self.cash,
                     "Paper ₹": round(self.cash * self.capital), "Shares": 0, "Price ₹": 0.0})
        return pd.DataFrame(rows)


def _cap(weights: dict[str, float], budget: float) -> dict[str, float]:
    """Scale to budget, then iteratively enforce position and sector caps."""
    w = {t: v for t, v in weights.items() if v > 0}
    if not w:
        return {}
    total = sum(w.values())
    w = {t: v / total * budget for t, v in w.items()}
    for _ in range(20):
        changed = False
        for t in w:
            if w[t] > LIMITS["max_position"] + 1e-9:
                w[t] = LIMITS["max_position"]
                changed = True
        sectors: dict[str, float] = {}
        for t, v in w.items():
            sectors[sector_of(t)] = sectors.get(sector_of(t), 0) + v
        for s, tot in sectors.items():
            if tot > LIMITS["max_sector"] + 1e-9:
                f = LIMITS["max_sector"] / tot
                for t in w:
                    if sector_of(t) == s:
                        w[t] *= f
                changed = True
        if not changed:
            break
    return w


def build(forecasts: dict[str, Forecast], close: pd.DataFrame, vols: dict[str, float]) -> Portfolio:
    notes = []
    raw = {}
    for t, f in forecasts.items():
        if f.probability >= LIMITS["min_prob"]:
            raw[t] = (f.probability - 0.45) / max(vols.get(t, 0.3), 0.1)   # edge per unit of risk
        else:
            notes.append(f"{name_of(t)} not held: P(beat Nifty) {f.probability:.0%} is below the {LIMITS['min_prob']:.0%} bar.")
    budget = 1 - LIMITS["min_cash"]
    w = _cap(raw, budget)
    if not w:
        return Portfolio({}, 1.0, notes + ["No stock clears the bar; the desk stays in cash. Doing nothing is a valid call."],
                         {}, [])
    # Drawdown control: replay the proposed mix over the last year.
    rets = close[list(w)].pct_change().iloc[-252:].fillna(0)
    path = (1 + rets @ pd.Series(w)).cumprod()
    mdd = float((path / path.cummax() - 1).min())
    if abs(mdd) > LIMITS["max_drawdown"]:
        scale = LIMITS["max_drawdown"] / abs(mdd)
        w = {t: v * scale for t, v in w.items()}
        notes.append(f"Exposure scaled to {scale:.0%}: the mix fell {mdd:.1%} at its worst last year, beyond the "
                     f"{LIMITS['max_drawdown']:.0%} drawdown limit.")
    cash = 1 - sum(w.values())
    pf = Portfolio(w, cash, notes)
    pf.risk = risk_metrics(w, close)
    pf.stress = stress_tests(w, close)
    return pf


def risk_metrics(w: dict[str, float], close: pd.DataFrame) -> dict[str, float]:
    rets = close[list(w) + [BENCHMARK]].pct_change().iloc[-252:].fillna(0)
    port = rets[list(w)] @ pd.Series(w)
    bench = rets[BENCHMARK]
    path = (1 + port).cumprod()
    beta = float(np.cov(port, bench)[0, 1] / (bench.var() + 1e-12))
    sectors: dict[str, float] = {}
    for t, v in w.items():
        sectors[sector_of(t)] = sectors.get(sector_of(t), 0) + v
    return {
        "expected_vol_ann": float(port.std() * np.sqrt(252)),
        "var95_1d": float(-np.percentile(port, 5)),
        "beta_vs_nifty": beta,
        "max_drawdown_1y_backtest": float((path / path.cummax() - 1).min()),
        "largest_position": max(w.values()),
        "largest_sector": max(sectors.values()),
        "invested": sum(w.values()),
    }


def stress_tests(w: dict[str, float], close: pd.DataFrame) -> list[dict]:
    out = []
    for name, start, end in HISTORICAL_SCENARIOS:
        window = close.loc[start:end]
        if len(window) < 2:
            continue
        r = window.iloc[-1] / window.iloc[0] - 1
        held = {t: v for t, v in w.items() if pd.notna(r.get(t))}
        port = float(sum(v * r[t] for t, v in held.items()))
        out.append({"scenario": name, "type": "historical replay", "portfolio": port,
                    "nifty": float(r[BENCHMARK]), "within_limit": port > -LIMITS["max_drawdown"]})
    hyp = float(sum(v * HYPOTHETICAL_HIKE.get(sector_of(t), -0.02) for t, v in w.items()))
    out.append({"scenario": "Hypothetical: RBI hikes 50 bps tomorrow", "type": "hypothetical", "portfolio": hyp,
                "nifty": -0.02, "within_limit": hyp > -LIMITS["max_drawdown"]})
    rets = close[list(w) + [BENCHMARK]].pct_change().iloc[-252:].fillna(0)
    betas = {t: float(np.cov(rets[t], rets[BENCHMARK])[0, 1] / (rets[BENCHMARK].var() + 1e-12)) for t in w}
    crash = float(sum(v * betas[t] * -0.10 for t, v in w.items()))
    out.append({"scenario": "Hypothetical: Nifty falls 10% (beta-scaled)", "type": "hypothetical", "portfolio": crash,
                "nifty": -0.10, "within_limit": crash > -LIMITS["max_drawdown"]})
    return out
