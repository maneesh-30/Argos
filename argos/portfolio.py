"""The Risk Manager: a long-only paper portfolio with hard limits and stress tests.

Limits (all enforced in code, all shown to the user):
  * max 15% in any one stock
  * max 30% in any one sector
  * at least 10% cash
  * if the 1-year historical max drawdown of the proposed mix exceeds 15%, exposure is scaled down
  * only stocks with P(beat Nifty) >= 50% are held, tilted toward higher edge per unit of risk; no edge -> stay in cash

Those are the "balanced" investor profile. "cautious" and "growth" tighten or loosen the same five limits;
the agents and their forecasts never change, only how much of each forecast the portfolio acts on.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from .data.universe import BENCHMARK, name_of, sector_of
from .models import Forecast

LIMITS = {"max_position": 0.15, "max_sector": 0.30, "min_cash": 0.10, "max_drawdown": 0.15, "min_prob": 0.50}
DEFAULT_CAPITAL = 1_000_000.0  # paper capital in rupees when the user has not chosen one
CASH_KEY = "Cash"
NIFTY_LABEL, PORTFOLIO_LABEL = "Nifty 50", "Portfolio"

TRADING_DAYS = 252  # one year of daily bars for risk and drawdown replays
EDGE_BASELINE = 0.45  # probability treated as "no edge" when sizing (slightly below the 50% bar)
DEFAULT_VOL = 0.3  # annual volatility assumed when a stock's is unknown
MIN_VOL = 0.1  # floor so a very quiet stock cannot get an outsized weight
VAR_PERCENTILE = 5  # 95% one-day value at risk
HIKE_MARKET_MOVE = -0.02  # market move assumed in the hypothetical RBI hike (also the default sector move)
CRASH_MOVE = -0.10  # hypothetical Nifty fall for the beta-scaled crash test
MIN_REPLAY_BARS = 2  # a scenario needs a start and an end price in the data
_CAP_TOLERANCE = 1e-9  # float slack before a cap counts as breached
_MAX_CAP_PASSES = 20  # position and sector caps interact; this many passes always converges in practice
_VAR_EPS = 1e-12  # avoids division by zero for a flat benchmark

HISTORICAL_SCENARIOS = [
    ("COVID crash (Feb-Mar 2020)", "2020-02-19", "2020-03-23"),
    ("RBI surprise 40 bps hike (May 2022)", "2022-05-03", "2022-05-12"),
    ("2022 rate-hike cycle (Apr-Jun 2022)", "2022-04-29", "2022-06-17"),
    ("Post-election shock (Jun 2024)", "2024-06-03", "2024-06-04"),
]
# Hypothetical +50 bps RBI hike: assumed sector moves (market -2% plus sector tilt).
HYPOTHETICAL_HIKE = {
    "Banks": -0.03,
    "NBFC": -0.06,
    "Realty": -0.08,
    "Auto": -0.04,
    "IT": -0.01,
    "FMCG": -0.015,
    "Pharma": -0.01,
    "Energy": -0.025,
}


@dataclass(frozen=True)
class RiskProfile:
    """An investor's risk appetite, expressed as the five hard limits the Risk Manager enforces."""

    name: str
    label: str
    description: str
    max_position: float  # largest weight in any one stock
    max_sector: float  # largest weight in any one sector
    min_cash: float  # smallest share of capital kept in cash
    max_drawdown: float  # worst 1-year replay drawdown tolerated before exposure is scaled down
    min_prob: float  # entry bar: minimum P(beat Nifty) for a stock to be held

    def limits(self) -> dict[str, float]:
        """The limits as a dict, in the same keys and order as ``LIMITS``."""
        return {
            "max_position": self.max_position,
            "max_sector": self.max_sector,
            "min_cash": self.min_cash,
            "max_drawdown": self.max_drawdown,
            "min_prob": self.min_prob,
        }


DEFAULT_PROFILE = "balanced"
PROFILES: dict[str, RiskProfile] = {
    "cautious": RiskProfile(
        name="cautious",
        label="Cautious",
        description="Smaller positions, a quarter in cash, a tighter drawdown limit and a higher entry bar.",
        max_position=0.10,
        max_sector=0.20,
        min_cash=0.25,
        max_drawdown=0.10,
        min_prob=0.55,
    ),
    DEFAULT_PROFILE: RiskProfile(
        name=DEFAULT_PROFILE,
        label="Balanced",
        description="The desk's standard limits: 15% per stock, 30% per sector, 10% cash, 15% drawdown.",
        max_position=LIMITS["max_position"],
        max_sector=LIMITS["max_sector"],
        min_cash=LIMITS["min_cash"],
        max_drawdown=LIMITS["max_drawdown"],
        min_prob=LIMITS["min_prob"],
    ),
    "growth": RiskProfile(
        name="growth",
        label="Growth",
        description="Larger positions, little cash and a wider drawdown limit; same 50% entry bar.",
        max_position=0.20,
        max_sector=0.40,
        min_cash=0.05,
        max_drawdown=0.25,
        min_prob=0.50,
    ),
}
BALANCED = PROFILES[DEFAULT_PROFILE]


def get_profile(profile: RiskProfile | str) -> RiskProfile:
    """Resolve a profile given by name or object; an unknown name is a caller bug, so it fails loudly."""
    if isinstance(profile, RiskProfile):
        return profile
    if profile not in PROFILES:
        raise KeyError(f"unknown risk profile {profile!r}; choose one of {sorted(PROFILES)}")
    return PROFILES[profile]


@dataclass
class Portfolio:
    """Proposed paper weights plus the notes, risk metrics and stress results that justify them."""

    weights: dict[str, float]
    cash: float
    notes: list[str] = field(default_factory=list)
    risk: dict[str, float] = field(default_factory=dict)
    stress: list[dict[str, Any]] = field(default_factory=list)
    capital: float = DEFAULT_CAPITAL
    profile: str = DEFAULT_PROFILE

    def with_capital(self, capital: float) -> Portfolio:
        """The same weights shown for a different amount of paper capital (display only, nothing re-runs)."""
        return replace(self, capital=float(capital))

    def rupees(self) -> dict[str, float]:
        """Rupee amount per holding at the current capital, with cash under the key ``"Cash"``."""
        out = {t: w * self.capital for t, w in self.weights.items()}
        out[CASH_KEY] = self.cash * self.capital
        return out

    def table(self, close: pd.DataFrame) -> pd.DataFrame:
        """Holdings as a display table in rupees and whole shares at the last close, cash last."""
        rows = []
        for t, w in sorted(self.weights.items(), key=lambda kv: -kv[1]):
            px = float(close[t].dropna().iloc[-1])
            rupees = w * self.capital
            rows.append(
                {
                    "Stock": name_of(t),
                    "Ticker": t,
                    "Sector": sector_of(t),
                    "Weight": w,
                    "Paper ₹": round(rupees),
                    "Shares": int(rupees // px),
                    "Price ₹": round(px, 2),
                }
            )
        rows.append(
            {
                "Stock": "Cash",
                "Ticker": "-",
                "Sector": "-",
                "Weight": self.cash,
                "Paper ₹": round(self.cash * self.capital),
                "Shares": 0,
                "Price ₹": 0.0,
            }
        )
        return pd.DataFrame(rows)


def _sector_totals(w: dict[str, float]) -> dict[str, float]:
    """Total weight per sector."""
    sectors: dict[str, float] = {}
    for t, v in w.items():
        sectors[sector_of(t)] = sectors.get(sector_of(t), 0) + v
    return sectors


def _clip_positions(w: dict[str, float], profile: RiskProfile = BALANCED) -> bool:
    """Clip every position to the single-stock cap in place; True if anything changed."""
    changed = False
    for t in w:
        if w[t] > profile.max_position + _CAP_TOLERANCE:
            w[t] = profile.max_position
            changed = True
    return changed


def _scale_sectors(w: dict[str, float], profile: RiskProfile = BALANCED) -> bool:
    """Scale every over-weight sector down to the sector cap in place; True if anything changed."""
    changed = False
    for s, tot in _sector_totals(w).items():
        if tot > profile.max_sector + _CAP_TOLERANCE:
            f = profile.max_sector / tot
            for t in w:
                if sector_of(t) == s:
                    w[t] *= f
            changed = True
    return changed


def _cap(weights: dict[str, float], budget: float, profile: RiskProfile = BALANCED) -> dict[str, float]:
    """Scale to budget, then iteratively enforce position and sector caps."""
    w = {t: v for t, v in weights.items() if v > 0}
    if not w:
        return {}
    total = sum(w.values())
    w = {t: v / total * budget for t, v in w.items()}
    for _ in range(_MAX_CAP_PASSES):
        positions_changed = _clip_positions(w, profile)
        sectors_changed = _scale_sectors(w, profile)
        if not (positions_changed or sectors_changed):
            break
    return w


def _raw_weights(
    forecasts: dict[str, Forecast], vols: dict[str, float], profile: RiskProfile
) -> tuple[dict[str, float], list[str]]:
    """Edge per unit of risk for every stock over the entry bar, plus a note for each one left out."""
    raw: dict[str, float] = {}
    notes: list[str] = []
    for t, f in forecasts.items():
        if f.probability >= profile.min_prob:
            raw[t] = (f.probability - EDGE_BASELINE) / max(vols.get(t, DEFAULT_VOL), MIN_VOL)
        else:
            notes.append(
                f"{name_of(t)} not held: P(beat Nifty) {f.probability:.0%} is below the {profile.min_prob:.0%} bar."
            )
    return raw, notes


def _replay_drawdown(w: dict[str, float], close: pd.DataFrame) -> float:
    """Worst peak-to-trough fall of the mix replayed over the last year (a negative number)."""
    rets = close[list(w)].pct_change().iloc[-TRADING_DAYS:].fillna(0)
    path = (1 + rets @ pd.Series(w)).cumprod()
    return float((path / path.cummax() - 1).min())


def _limit_drawdown(
    w: dict[str, float], close: pd.DataFrame, profile: RiskProfile
) -> tuple[dict[str, float], str]:
    """Scale exposure down when the 1-year replay breaches the drawdown limit; the note says why ("" if not)."""
    mdd = _replay_drawdown(w, close)
    if abs(mdd) <= profile.max_drawdown:
        return w, ""
    scale = profile.max_drawdown / abs(mdd)
    note = (
        f"Exposure scaled to {scale:.0%}: the mix fell {mdd:.1%} at its worst last year, beyond the "
        f"{profile.max_drawdown:.0%} drawdown limit."
    )
    return {t: v * scale for t, v in w.items()}, note


def build(
    forecasts: dict[str, Forecast],
    close: pd.DataFrame,
    vols: dict[str, float],
    profile: RiskProfile | str = DEFAULT_PROFILE,
) -> Portfolio:
    """Size stocks that clear the profile's entry bar by edge per unit of risk, then apply every hard limit.

    The default ("balanced") profile is exactly ``LIMITS``, so callers that pass no profile are unchanged.
    """
    prof = get_profile(profile)
    raw, notes = _raw_weights(forecasts, vols, prof)
    w = _cap(raw, 1 - prof.min_cash, prof)
    if not w:
        return Portfolio(
            {},
            1.0,
            notes + ["No stock clears the bar; the desk stays in cash. Doing nothing is a valid call."],
            {},
            [],
            profile=prof.name,
        )
    w, dd_note = _limit_drawdown(w, close, prof)
    if dd_note:
        notes.append(dd_note)
    pf = Portfolio(w, 1 - sum(w.values()), notes, profile=prof.name)
    pf.risk = risk_metrics(w, close)
    pf.stress = stress_tests(w, close, prof)
    return pf


def equity_curve(
    weights: dict[str, float], close: pd.DataFrame, capital: float = DEFAULT_CAPITAL
) -> pd.DataFrame:
    """Paper replay: daily value of today's weights (cash earns nothing) vs the same capital in the Nifty.

    Uses the same one-year window and return arithmetic as ``risk_metrics``, so the curve's worst fall
    is the "1y backtest max drawdown" shown next to it. It is hindsight: these weights were chosen today.
    """
    held = list(weights)
    rets = close[held + [BENCHMARK]].pct_change().iloc[-TRADING_DAYS:].fillna(0)
    port = rets[held] @ pd.Series(weights, dtype=float) if held else pd.Series(0.0, index=rets.index)
    return pd.DataFrame(
        {
            PORTFOLIO_LABEL: capital * (1 + port).cumprod(),
            NIFTY_LABEL: capital * (1 + rets[BENCHMARK]).cumprod(),
        }
    )


def risk_metrics(w: dict[str, float], close: pd.DataFrame) -> dict[str, float]:
    """One-year backtest risk of the proposed mix: volatility, VaR, beta, drawdown and concentration."""
    rets = close[list(w) + [BENCHMARK]].pct_change().iloc[-TRADING_DAYS:].fillna(0)
    port = rets[list(w)] @ pd.Series(w)
    bench = rets[BENCHMARK]
    path = (1 + port).cumprod()
    beta = float(np.cov(port, bench)[0, 1] / (bench.var() + _VAR_EPS))
    sectors = _sector_totals(w)
    return {
        "expected_vol_ann": float(port.std() * np.sqrt(TRADING_DAYS)),
        "var95_1d": float(-np.percentile(port, VAR_PERCENTILE)),
        "beta_vs_nifty": beta,
        "max_drawdown_1y_backtest": float((path / path.cummax() - 1).min()),
        "largest_position": max(w.values()),
        "largest_sector": max(sectors.values()),
        "invested": sum(w.values()),
    }


def stress_tests(
    w: dict[str, float], close: pd.DataFrame, profile: RiskProfile = BALANCED
) -> list[dict[str, Any]]:
    """Historical replays plus two hypothetical shocks, each flagged against the profile's drawdown limit."""
    limit = profile.max_drawdown
    out: list[dict[str, Any]] = []
    for name, start, end in HISTORICAL_SCENARIOS:
        window = close.loc[start:end]
        if len(window) < MIN_REPLAY_BARS:
            continue
        r = window.iloc[-1] / window.iloc[0] - 1
        held = {t: v for t, v in w.items() if pd.notna(r.get(t))}
        port = float(sum(v * r[t] for t, v in held.items()))
        out.append(
            {
                "scenario": name,
                "type": "historical replay",
                "portfolio": port,
                "nifty": float(r[BENCHMARK]),
                "within_limit": port > -limit,
            }
        )
    hyp = float(sum(v * HYPOTHETICAL_HIKE.get(sector_of(t), HIKE_MARKET_MOVE) for t, v in w.items()))
    out.append(
        {
            "scenario": "Hypothetical: RBI hikes 50 bps tomorrow",
            "type": "hypothetical",
            "portfolio": hyp,
            "nifty": HIKE_MARKET_MOVE,
            "within_limit": hyp > -limit,
        }
    )
    rets = close[list(w) + [BENCHMARK]].pct_change().iloc[-TRADING_DAYS:].fillna(0)
    betas = {t: float(np.cov(rets[t], rets[BENCHMARK])[0, 1] / (rets[BENCHMARK].var() + _VAR_EPS)) for t in w}
    crash = float(sum(v * betas[t] * CRASH_MOVE for t, v in w.items()))
    out.append(
        {
            "scenario": "Hypothetical: Nifty falls 10% (beta-scaled)",
            "type": "hypothetical",
            "portfolio": crash,
            "nifty": CRASH_MOVE,
            "within_limit": crash > -limit,
        }
    )
    return out
