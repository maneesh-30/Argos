"""Top of the results: the plain-language answer first, then alerts and the five headline numbers."""

from __future__ import annotations

from typing import Any

import streamlit as st

from argos import __version__
from argos.data.universe import name_of
from argos.glossary import define
from argos.pipeline import DeskRun
from argos.ui.data import DeskData
from argos.ui.format import pp_change, up_down
from argos.ui_safety import escape_md

PROB_HELP = "Probability that the stock's return beats the Nifty 50 index over the next 20 trading days."
CITATION_HELP = "Share of the agents' claims whose citation checked out against the evidence."
CALL_HELP = "Outperform, underperform or no edge, with how confident the desk is."
KEPT_OUT_HELP = "News items the Security Gate did not let change the number (rumours, hype or tricks)."
COST_HELP = (
    "What the language-model calls in this run cost, and how long the run took. Trades are paper only."
)


def _with_terms(text: str, *terms: str) -> str:
    """A tooltip: the metric's own description followed by plain-English definitions of its jargon."""
    return " ".join([text, *(f"{t}: {define(t)}" for t in terms)])


METRIC_HELP = {
    "probability": _with_terms(PROB_HELP, "Probability", "Nifty 50"),
    "call": _with_terms(CALL_HELP, "Edge", "Coin flip"),
    "citation": _with_terms(CITATION_HELP, "Citation"),
    "kept_out": _with_terms(KEPT_OUT_HELP, "Prompt injection", "Pump and dump"),
    "cost": _with_terms(COST_HELP, "Paper trading"),
}


def kept_out(run: DeskRun) -> int:
    """How many feed items the Security Gate did not accept as-is."""
    return sum(1 for v in run.verdicts.values() if v.status != "accepted")


def render_title(focus: str, data: DeskData) -> Any:
    """Title, then an empty slot for the summary (filled after the run), then the data-source line."""
    st.title(f"👁️ Argos research desk · {name_of(focus)}")
    summary_box = st.container()
    st.caption(
        f"Data: {escape_md(data.price_src)} · {escape_md(data.news_src)} · {len(data.news_docs)} documents"
        f" · v{__version__}"
    )
    return summary_box


def render_summary(summary_box: Any, run: DeskRun, focus: str) -> None:
    """The answer in one paragraph, placed under the title so beginners read it before any chart."""
    fc = run.reports[focus].forecast
    with summary_box:
        st.markdown(
            f"**In plain words:** Argos estimates a **{fc.probability:.0%}** chance that {name_of(focus)} does "
            f"better than the Nifty 50 over the next 4 weeks. Call: **{fc.direction}** "
            f"({escape_md(fc.confidence_label)}). "
            f"{kept_out(run)} of {len(run.verdicts)} news items were kept out by the Security Gate. "
            "This is a probability, not a promise, and not investment advice."
        )


def render_alerts(run: DeskRun) -> None:
    """Campaign and manipulation alerts, escaped because they quote untrusted items."""
    for alert in run.alerts:
        st.warning("🚨 Alert: " + escape_md(alert))


def _probability_delta(probability: float, prev: float | None) -> str | None:
    """Before/after change in words and symbols, or None on the first run."""
    if prev is None:
        return None
    return f"{pp_change(probability - prev)} vs last run ({up_down(probability - prev)})"


def render_headline(run: DeskRun, focus: str, prev: float | None) -> None:
    """Five metrics a reader can scan in seconds."""
    rep = run.reports[focus]
    fc = rep.forecast
    st.header("Headline numbers")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric(
        "P(beats Nifty 50 in 4 weeks)",
        f"{fc.probability:.0%}",
        delta=_probability_delta(fc.probability, prev),
        help=METRIC_HELP["probability"],
    )
    m2.metric("Call", fc.direction, fc.confidence_label, delta_color="off", help=METRIC_HELP["call"])
    m3.metric(
        "Citation accuracy",
        f"{rep.citations.accuracy:.0%}",
        f"{rep.citations.passed}/{rep.citations.checked} claims verified",
        delta_color="off",
        help=METRIC_HELP["citation"],
    )
    m4.metric(
        "Items kept out by the gate",
        kept_out(run),
        f"of {len(run.verdicts)} checked",
        delta_color="off",
        help=METRIC_HELP["kept_out"],
    )
    m5.metric(
        "Run cost",
        f"₹{run.usage['cost_inr']:.2f}",
        f"{run.usage['llm_calls']} LLM calls · {run.seconds:.1f}s",
        delta_color="off",
        help=METRIC_HELP["cost"],
    )
