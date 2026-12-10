"""Investor risk profiles: balanced is exactly today's limits, the others tighten or loosen them."""

import dataclasses

import pandas as pd
import pytest

from argos.data.universe import BENCHMARK, sector_of
from argos.portfolio import (
    DEFAULT_PROFILE,
    LIMITS,
    NIFTY_LABEL,
    PORTFOLIO_LABEL,
    PROFILES,
    TRADING_DAYS,
    _cap,
    build,
    equity_curve,
    get_profile,
    risk_metrics,
)


def _inputs(desk_run):
    forecasts = {t: r.forecast for t, r in desk_run.reports.items()}
    vols = {t: r.metrics.values["vol_ann"] for t, r in desk_run.reports.items()}
    return forecasts, vols


def test_balanced_profile_is_exactly_the_old_limits():
    assert PROFILES[DEFAULT_PROFILE].limits() == LIMITS
    assert list(PROFILES[DEFAULT_PROFILE].limits()) == list(LIMITS)


def test_profiles_are_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        PROFILES["growth"].max_position = 1.0  # type: ignore[misc]


def test_cautious_is_tighter_and_growth_looser_than_balanced():
    c, b, g = PROFILES["cautious"], PROFILES["balanced"], PROFILES["growth"]
    assert c.max_position < b.max_position < g.max_position
    assert c.max_sector < b.max_sector < g.max_sector
    assert c.min_cash > b.min_cash > g.min_cash
    assert c.max_drawdown < b.max_drawdown < g.max_drawdown
    assert c.min_prob >= b.min_prob >= g.min_prob


def test_get_profile_by_name_object_and_unknown():
    assert get_profile("growth") is PROFILES["growth"]
    assert get_profile(PROFILES["cautious"]) is PROFILES["cautious"]
    with pytest.raises(KeyError):
        get_profile("yolo")


def test_default_build_matches_explicit_balanced(desk_run, prices):
    close, _ = prices
    forecasts, vols = _inputs(desk_run)
    default = build(forecasts, close, vols)
    explicit = build(forecasts, close, vols, "balanced")
    assert default.weights == explicit.weights == desk_run.portfolio.weights
    assert default.cash == explicit.cash and default.notes == explicit.notes
    assert default.risk == desk_run.portfolio.risk and default.stress == desk_run.portfolio.stress


@pytest.mark.parametrize("name", list(PROFILES))
def test_every_profile_respects_its_own_limits(desk_run, prices, name):
    close, _ = prices
    forecasts, vols = _inputs(desk_run)
    prof = PROFILES[name]
    pf = build(forecasts, close, vols, prof)
    assert pf.profile == name
    assert pf.cash >= prof.min_cash - 1e-9
    assert all(w <= prof.max_position + 1e-9 for w in pf.weights.values())
    sectors: dict[str, float] = {}
    for t, w in pf.weights.items():
        sectors[sector_of(t)] = sectors.get(sector_of(t), 0) + w
    assert all(v <= prof.max_sector + 1e-9 for v in sectors.values())
    assert all(forecasts[t].probability >= prof.min_prob for t in pf.weights)


def test_cautious_holds_more_cash_than_growth(desk_run, prices):
    close, _ = prices
    forecasts, vols = _inputs(desk_run)
    cautious = build(forecasts, close, vols, "cautious")
    growth = build(forecasts, close, vols, "growth")
    assert cautious.cash > growth.cash


def test_cap_uses_the_profile_caps():
    raw = {"HDFCBANK.NS": 5, "ICICIBANK.NS": 5, "SBIN.NS": 5, "INFY.NS": 1}
    tight = _cap(raw, 0.75, PROFILES["cautious"])
    assert max(tight.values()) <= PROFILES["cautious"].max_position + 1e-9
    banks = sum(v for t, v in tight.items() if sector_of(t) == "Banks")
    assert banks <= PROFILES["cautious"].max_sector + 1e-9


def test_entry_bar_keeps_marginal_stocks_out_for_cautious(desk_run, prices):
    close, _ = prices
    forecasts, vols = _inputs(desk_run)
    marginal = {t: f for t, f in forecasts.items() if 0.5 <= f.probability < 0.55}
    if not marginal:
        pytest.skip("no forecast between 50% and 55% in this snapshot")
    pf = build(forecasts, close, vols, "cautious")
    assert not set(marginal) & set(pf.weights)


def test_capital_is_display_only(desk_run):
    pf = desk_run.portfolio
    big = pf.with_capital(5_000_000)
    assert big.weights == pf.weights and big.cash == pf.cash and big.capital == 5_000_000
    rupees = big.rupees()
    assert rupees["Cash"] == pytest.approx(pf.cash * 5_000_000)
    assert sum(rupees.values()) == pytest.approx(5_000_000)


def test_equity_curve_matches_risk_metrics_drawdown(desk_run, prices):
    close, _ = prices
    w = desk_run.portfolio.weights
    curve = equity_curve(w, close, capital=100.0)
    assert list(curve.columns) == [PORTFOLIO_LABEL, NIFTY_LABEL]
    assert len(curve) == TRADING_DAYS
    port = curve[PORTFOLIO_LABEL]
    mdd = float((port / port.cummax() - 1).min())
    assert mdd == pytest.approx(risk_metrics(w, close)["max_drawdown_1y_backtest"])


def test_equity_curve_all_cash_is_flat_and_nifty_tracks_index():
    idx = pd.bdate_range("2024-01-01", periods=5)
    close = pd.DataFrame({BENCHMARK: [100, 110, 99, 121, 121]}, index=idx, dtype=float)
    curve = equity_curve({}, close, capital=1000.0)
    assert (curve[PORTFOLIO_LABEL] == 1000.0).all()
    assert curve[NIFTY_LABEL].iloc[-1] == pytest.approx(1210.0)
