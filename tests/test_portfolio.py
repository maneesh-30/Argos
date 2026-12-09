"""Risk manager: hard limits always hold, no edge means cash, stress tests are reported."""

import pytest

from argos.data.universe import sector_of
from argos.portfolio import LIMITS, _cap


def test_limits_hold_on_the_real_run(desk_run):
    pf = desk_run.portfolio
    assert pf.cash >= LIMITS["min_cash"] - 1e-9
    assert all(w <= LIMITS["max_position"] + 1e-9 for w in pf.weights.values())
    sectors = {}
    for t, w in pf.weights.items():
        sectors[sector_of(t)] = sectors.get(sector_of(t), 0) + w
    assert all(v <= LIMITS["max_sector"] + 1e-9 for v in sectors.values())
    assert sum(pf.weights.values()) + pf.cash == pytest.approx(1.0, abs=1e-6)


def test_only_stocks_with_an_edge_are_held(desk_run):
    for t in desk_run.portfolio.weights:
        assert desk_run.reports[t].forecast.probability >= LIMITS["min_prob"]


def test_cap_enforces_position_and_sector_limits():
    w = _cap({"HDFCBANK.NS": 5, "ICICIBANK.NS": 5, "SBIN.NS": 5, "INFY.NS": 1}, 0.9)
    assert all(v <= LIMITS["max_position"] + 1e-9 for v in w.values())
    banks = sum(v for t, v in w.items() if sector_of(t) == "Banks")
    assert banks <= LIMITS["max_sector"] + 1e-9


def test_cap_of_nothing_is_cash():
    assert _cap({}, 0.9) == {} and _cap({"INFY.NS": 0}, 0.9) == {}


def test_stress_tests_cover_history_and_hypotheticals(desk_run):
    names = " ".join(s.get("name", s.get("scenario", "")) for s in desk_run.portfolio.stress)
    assert "COVID" in names and "2022" in names and "bps" in names.lower()


def test_portfolio_table_has_cash_row(desk_run, prices):
    close, _ = prices
    tbl = desk_run.portfolio.table(close)
    assert tbl.iloc[-1]["Stock"] == "Cash"
