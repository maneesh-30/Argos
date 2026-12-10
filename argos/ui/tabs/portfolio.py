"""Portfolio & risk tab: risk appetite and capital, the paper portfolio, its 1-year replay, limits and stress tests.

Changing the risk appetite or the capital only re-sizes the portfolio from the forecasts already made; the
agents are not run again, so the probabilities never change with the user's preferences.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from argos.data.universe import name_of, sector_of
from argos.pipeline import DeskRun
from argos.portfolio import (
    DEFAULT_CAPITAL,
    DEFAULT_PROFILE,
    NIFTY_LABEL,
    PORTFOLIO_LABEL,
    PROFILES,
    Portfolio,
    RiskProfile,
    build,
    equity_curve,
)
from argos.ui.format import CB_DOWN, CB_UP, limit_mark, pp_change, up_down
from argos.ui_safety import escape_md

# Typed to match pandas Styler.format, whose dict parameter is invariant in its value type.
HOLDINGS_FORMAT: dict[Any, str | Callable[[object], str] | None] = {
    "Weight": "{:.1%}",
    "Paper ₹": "₹{:,.0f}",
    "Price ₹": "₹{:,.2f}",
}
STRESS_COLUMNS = {"scenario": "Scenario", "type": "Type"}
PROFILE_HELP = (
    "How much risk the paper portfolio may take. Cautious: smaller positions, 25% cash, a 10% drawdown "
    "limit and a 55% entry bar. Balanced: the desk's standard limits. Growth: larger positions, 5% cash and "
    "a 25% drawdown limit. The forecasts themselves never change; only how much of each one is acted on."
)
CAPITAL_HELP = "Paper money only, used to show rupee amounts. Nothing is traded."
MIN_CAPITAL, MAX_CAPITAL, CAPITAL_STEP = 10_000.0, 100_000_000.0, 10_000.0
PROFILE_CACHE_KEY = "portfolio_by_profile"  # {(run_id, profile): Portfolio}, so reruns do not re-size
CHART_HEIGHT = 380
SUMMARY_EVERY_N_DAYS = 21  # one row per trading month in the text version of the chart


def _profile_label(name: str) -> str:
    """Radio option text: the profile's display label."""
    return PROFILES[name].label


def _choose_profile() -> RiskProfile:
    """Horizontal radio for the investor's risk appetite; balanced by default."""
    names = list(PROFILES)
    name = st.radio(
        "Your risk appetite",
        names,
        index=names.index(DEFAULT_PROFILE),
        format_func=_profile_label,
        horizontal=True,
        help=PROFILE_HELP,
        key="risk_profile",
    )
    profile = PROFILES[str(name)]
    st.caption(profile.description)
    return profile


def _choose_capital() -> float:
    """Paper capital in rupees, for display only."""
    value = st.number_input(
        "Paper capital (₹)",
        min_value=MIN_CAPITAL,
        max_value=MAX_CAPITAL,
        value=DEFAULT_CAPITAL,
        step=CAPITAL_STEP,
        format="%.0f",
        help=CAPITAL_HELP,
        key="paper_capital",
    )
    return float(value)


def _portfolio_for(run: DeskRun, close: pd.DataFrame, profile: RiskProfile) -> Portfolio:
    """The run's portfolio re-sized for a profile (cached per run), reusing the run's own forecasts."""
    if profile.name == run.portfolio.profile:
        return run.portfolio
    cache = cast(dict[tuple[str, str], Portfolio], st.session_state.setdefault(PROFILE_CACHE_KEY, {}))
    key = (run.run_id, profile.name)
    if key not in cache:
        forecasts = {t: r.forecast for t, r in run.reports.items()}
        vols = {t: r.metrics.values["vol_ann"] for t, r in run.reports.items()}
        cache[key] = build(forecasts, close, vols, profile)
    return cache[key]


def _render_risk_metrics(risk: dict[str, float]) -> None:
    """Four risk numbers side by side."""
    c = st.columns(4)
    c[0].metric("Expected volatility (ann.)", f"{risk['expected_vol_ann']:.1%}")
    c[1].metric("1-day 95% VaR", f"{risk['var95_1d']:.2%}")
    c[2].metric("Beta vs Nifty", f"{risk['beta_vs_nifty']:.2f}")
    c[3].metric("1y backtest max drawdown", f"{risk['max_drawdown_1y_backtest']:.1%}")


def _render_limits(pf: Portfolio, profile: RiskProfile) -> None:
    """Each hard limit of the chosen profile next to the current value, with the verdict spelled out."""
    r = pf.risk
    st.markdown(f"### Limits enforced in code ({profile.label} profile)")
    st.markdown(
        f"- Max per stock: {profile.max_position:.0%} (largest now {r['largest_position']:.1%}) "
        f"{limit_mark(r['largest_position'], profile.max_position)}\n"
        f"- Max per sector: {profile.max_sector:.0%} (largest now {r['largest_sector']:.1%}) "
        f"{limit_mark(r['largest_sector'], profile.max_sector)}\n"
        f"- Min cash: {profile.min_cash:.0%} (now {pf.cash:.1%}) "
        f"{limit_mark(pf.cash, profile.min_cash, higher_is_ok=True)}\n"
        f"- Drawdown limit: {profile.max_drawdown:.0%} on a 1-year replay of the mix\n"
        f"- Only stocks with P(beat Nifty) ≥ {profile.min_prob:.0%} are held"
    )


def _stress_table(pf: Portfolio) -> pd.DataFrame:
    """Stress results with signed percentages and a spelled-out pass/fail."""
    sdf = pd.DataFrame(pf.stress)
    sdf["Portfolio"] = sdf.pop("portfolio").map(lambda x: f"{x:+.1%}")
    sdf["Nifty 50"] = sdf.pop("nifty").map(lambda x: f"{x:+.1%}")
    sdf["Within limit"] = sdf.pop("within_limit").map(lambda x: "✅ yes" if x else "❌ no")
    return sdf.rename(columns=STRESS_COLUMNS)


def _equity_figure(curve: pd.DataFrame) -> go.Figure:
    """Two lines, told apart by colour (Okabe-Ito), dash pattern and legend name, never colour alone."""
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(x=curve.index, y=curve[PORTFOLIO_LABEL], name="Paper portfolio", line={"color": CB_UP})
    )
    fig.add_trace(
        go.Scatter(
            x=curve.index,
            y=curve[NIFTY_LABEL],
            name="Nifty 50 (same capital)",
            line={"color": CB_DOWN, "dash": "dash"},
        )
    )
    fig.update_layout(
        title="1-year paper replay: today's weights vs the Nifty 50",
        height=CHART_HEIGHT,
        yaxis_title="Value (₹)",
        margin=dict(t=50, b=10),
        legend=dict(orientation="h"),
    )
    return fig


def _curve_summary(curve: pd.DataFrame) -> str:
    """One sentence with the start, end and worst fall of both lines."""
    parts = []
    for col, label in ((PORTFOLIO_LABEL, "the paper portfolio"), (NIFTY_LABEL, "the Nifty 50")):
        s = curve[col]
        total = s.iloc[-1] / s.iloc[0] - 1
        worst = float((s / s.cummax() - 1).min())
        parts.append(f"{label} ended at ₹{s.iloc[-1]:,.0f} ({total:+.1%}, worst fall {worst:.1%})")
    return "Chart summary: over the last year, " + "; ".join(parts) + "."


def _curve_table(curve: pd.DataFrame) -> pd.DataFrame:
    """Roughly monthly values of both lines, the same numbers as the chart in text."""
    sample = curve.iloc[::SUMMARY_EVERY_N_DAYS]
    if sample.index[-1] != curve.index[-1]:
        sample = pd.concat([sample, curve.iloc[[-1]]])
    return pd.DataFrame(
        {
            "Date": [pd.Timestamp(d).date().isoformat() for d in sample.index],
            "Paper portfolio ₹": [f"₹{v:,.0f}" for v in sample[PORTFOLIO_LABEL]],
            "Nifty 50 ₹": [f"₹{v:,.0f}" for v in sample[NIFTY_LABEL]],
        }
    )


def _render_equity_curve(pf: Portfolio, close: pd.DataFrame) -> None:
    """Replay chart with a text summary and a table, so the chart is never the only way to read it."""
    st.markdown("### 1-year paper replay")
    curve = equity_curve(pf.weights, close, pf.capital)
    st.plotly_chart(_equity_figure(curve), width="stretch")
    st.caption(
        _curve_summary(curve) + " Hindsight check only: these weights were chosen today, so this is not "
        "a track record. Solid blue line: portfolio; dashed orange line: Nifty 50."
    )
    with st.expander("Chart as text: monthly values"):
        st.dataframe(_curve_table(curve), width="stretch", hide_index=True)


def _render_holdings(pf: Portfolio, close: pd.DataFrame, profile: RiskProfile) -> None:
    """Holdings in rupees, the replay, risk, limits and stress tests (only when something is held)."""
    st.dataframe(pf.table(close).style.format(HOLDINGS_FORMAT), width="stretch", hide_index=True)
    _render_equity_curve(pf, close)
    _render_risk_metrics(pf.risk)
    _render_limits(pf, profile)
    st.markdown("### Stress tests")
    st.dataframe(_stress_table(pf), width="stretch", hide_index=True)


def _change_vs_last(ticker: str, probability: float, prev: dict[str, float]) -> str:
    """Before/after change for one stock, blank when there is no earlier run."""
    if ticker not in prev:
        return ""
    return f"{pp_change(probability - prev[ticker])} {up_down(probability - prev[ticker])}"


def _forecasts_table(run: DeskRun, prev: dict[str, float]) -> pd.DataFrame:
    """One row per stock in the universe."""
    return pd.DataFrame(
        [
            {
                "Stock": name_of(t),
                "Sector": sector_of(t),
                "P(beat Nifty)": f"{r.forecast.probability:.0%}",
                "Call": r.forecast.direction,
                "Δ vs last run": _change_vs_last(t, r.forecast.probability, prev),
            }
            for t, r in run.reports.items()
        ]
    )


def render(run: DeskRun, close: pd.DataFrame, prev: dict[str, float]) -> None:
    """Draw the portfolio tab."""
    st.header("Portfolio & risk")
    left, right = st.columns([3, 2])
    with left:
        profile = _choose_profile()
    with right:
        capital = _choose_capital()
    pf = _portfolio_for(run, close, profile).with_capital(capital)
    st.markdown(f"**Paper portfolio of ₹{pf.capital:,.0f}** (simulated only, no real trades).")
    if pf.weights:
        _render_holdings(pf, close, profile)
    for note in pf.notes:
        st.caption("• " + escape_md(note))
    st.markdown("### All forecasts")
    st.dataframe(_forecasts_table(run, prev), width="stretch", hide_index=True)
