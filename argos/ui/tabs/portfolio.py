"""Portfolio & risk tab: the paper portfolio, the limits enforced in code, stress tests and every forecast."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pandas as pd
import streamlit as st

from argos.data.universe import name_of, sector_of
from argos.pipeline import DeskRun
from argos.portfolio import LIMITS, Portfolio
from argos.ui.format import limit_mark, pp_change, up_down
from argos.ui_safety import escape_md

# Typed to match pandas Styler.format, whose dict parameter is invariant in its value type.
HOLDINGS_FORMAT: dict[Any, str | Callable[[object], str] | None] = {"Weight": "{:.1%}", "Paper ₹": "₹{:,.0f}", "Price ₹": "₹{:,.2f}"}
STRESS_COLUMNS = {"scenario": "Scenario", "type": "Type"}


def _render_risk_metrics(risk: dict[str, float]) -> None:
    """Four risk numbers side by side."""
    c = st.columns(4)
    c[0].metric("Expected volatility (ann.)", f"{risk['expected_vol_ann']:.1%}")
    c[1].metric("1-day 95% VaR", f"{risk['var95_1d']:.2%}")
    c[2].metric("Beta vs Nifty", f"{risk['beta_vs_nifty']:.2f}")
    c[3].metric("1y backtest max drawdown", f"{risk['max_drawdown_1y_backtest']:.1%}")


def _render_limits(pf: Portfolio) -> None:
    """Each hard limit next to the current value, with the verdict spelled out."""
    r = pf.risk
    st.markdown("### Limits enforced in code")
    st.markdown(
        f"- Max per stock: {LIMITS['max_position']:.0%} (largest now {r['largest_position']:.1%}) "
        f"{limit_mark(r['largest_position'], LIMITS['max_position'])}\n"
        f"- Max per sector: {LIMITS['max_sector']:.0%} (largest now {r['largest_sector']:.1%}) "
        f"{limit_mark(r['largest_sector'], LIMITS['max_sector'])}\n"
        f"- Min cash: {LIMITS['min_cash']:.0%} (now {pf.cash:.1%}) "
        f"{limit_mark(pf.cash, LIMITS['min_cash'], higher_is_ok=True)}\n"
        f"- Drawdown limit: {LIMITS['max_drawdown']:.0%} on a 1-year replay of the mix\n"
        f"- Only stocks with P(beat Nifty) ≥ {LIMITS['min_prob']:.0%} are held")


def _stress_table(pf: Portfolio) -> pd.DataFrame:
    """Stress results with signed percentages and a spelled-out pass/fail."""
    sdf = pd.DataFrame(pf.stress)
    sdf["Portfolio"] = sdf.pop("portfolio").map(lambda x: f"{x:+.1%}")
    sdf["Nifty 50"] = sdf.pop("nifty").map(lambda x: f"{x:+.1%}")
    sdf["Within limit"] = sdf.pop("within_limit").map(lambda x: "✅ yes" if x else "❌ no")
    return sdf.rename(columns=STRESS_COLUMNS)


def _render_holdings(pf: Portfolio, close: pd.DataFrame) -> None:
    """Holdings, risk, limits and stress tests (only when something is held)."""
    st.dataframe(pf.table(close).style.format(HOLDINGS_FORMAT), width="stretch", hide_index=True)
    _render_risk_metrics(pf.risk)
    _render_limits(pf)
    st.markdown("### Stress tests")
    st.dataframe(_stress_table(pf), width="stretch", hide_index=True)


def _change_vs_last(ticker: str, probability: float, prev: dict[str, float]) -> str:
    """Before/after change for one stock, blank when there is no earlier run."""
    if ticker not in prev:
        return ""
    return f"{pp_change(probability - prev[ticker])} {up_down(probability - prev[ticker])}"


def _forecasts_table(run: DeskRun, prev: dict[str, float]) -> pd.DataFrame:
    """One row per stock in the universe."""
    return pd.DataFrame([{"Stock": name_of(t), "Sector": sector_of(t), "P(beat Nifty)": f"{r.forecast.probability:.0%}",
                          "Call": r.forecast.direction,
                          "Δ vs last run": _change_vs_last(t, r.forecast.probability, prev)}
                         for t, r in run.reports.items()])


def render(run: DeskRun, close: pd.DataFrame, prev: dict[str, float]) -> None:
    """Draw the portfolio tab."""
    st.header("Portfolio & risk")
    pf = run.portfolio
    st.markdown(f"**Paper portfolio of ₹{pf.capital:,.0f}** (simulated only, no real trades).")
    if pf.weights:
        _render_holdings(pf, close)
    for note in pf.notes:
        st.caption("• " + escape_md(note))
    st.markdown("### All forecasts")
    st.dataframe(_forecasts_table(run, prev), width="stretch", hide_index=True)
