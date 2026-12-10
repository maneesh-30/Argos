"""Debate tab: who wrote what, each agent's fact-checked points with citations, and what was kept out."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from argos.explain import BEAR, BULL, DISSENT_MAX, MAX_CITES_COUNTED, dissent_score
from argos.models import Argument, Fact
from argos.pipeline import DeskRun, StockReport
from argos.ui_safety import escape_md, md_link, safe_url, sanitize_rich

AGENT_ICONS = {"Bull": "🐂", "Bear": "🐻", "Sceptic": "🧐"}
REBUTTAL_ICON = "↩️"
REBUTTAL = "rebuttal"
METRIC_PREFIX = "M:"
QUOTE_PREVIEW_CHARS = 220


def _trace_row(t: dict[str, Any]) -> dict[str, Any]:
    """One row of the who-wrote-what table."""
    return {
        "Agent": t["agent"],
        "Engine": "LLM" if t["engine"] == "llm" else "Rules",
        "Model": t.get("model", "-"),
        "Tokens": t.get("tokens", 0),
        "Seconds": t.get("seconds", 0.0),
        "Note": t["reason"],
    }


def _render_trace(trace: list[dict[str, Any]]) -> None:
    """Show which agent used an LLM and which fell back to rules, so nothing is passed off as AI (or not)."""
    if not trace:
        st.caption(
            "Engine: deterministic rules (no LLM configured). Set ARGOS_LLM_PROVIDER and a key to let "
            "the agents write with a language model; the probability is computed the same way."
        )
        return
    st.markdown(
        "**Who wrote what in this run** (the LLM only writes text; the number always comes from the "
        "scoring engine, and every point below is fact-checked either way)"
    )
    st.dataframe(pd.DataFrame([_trace_row(t) for t in trace]), hide_index=True, width="stretch")


def _show_cites(cites: list[str], facts: dict[str, Fact], report: StockReport) -> None:
    """Expand each citation to its source quote or computed metric; only http(s) links are clickable."""
    metrics = report.metrics
    for c in cites:
        if c in facts:
            f = facts[c]
            st.caption(
                f"↳ **{escape_md(c)}** · {escape_md(f.source)} · “{escape_md(f.quote, max_len=QUOTE_PREVIEW_CHARS)}” "
                + (md_link("link", f.url) if safe_url(f.url) else "")
            )
        elif c.startswith(METRIC_PREFIX) and c[len(METRIC_PREFIX) :] in metrics.values:
            st.caption(
                f"↳ **{escape_md(c)}** · {escape_md(metrics.describe(c[len(METRIC_PREFIX) :]))} "
                f"(computed from yfinance prices, as of {metrics.last_date})"
            )


def _render_argument(arg: Argument, facts: dict[str, Fact], report: StockReport) -> None:
    """One agent's surviving points, each followed by its evidence."""
    st.markdown(f"#### {AGENT_ICONS.get(arg.agent.split()[0], REBUTTAL_ICON)} {escape_md(arg.agent)}")
    if not arg.points:
        st.caption("No point survived the fact-checker.")
    for pt in arg.points:
        st.markdown(f"- {sanitize_rich(pt['text'])}")
        _show_cites(pt.get("cites", []), facts, report)


def _render_dissent(report: StockReport) -> None:
    """How far apart the Bull and Bear are, as a bar plus words and numbers (not a bar alone)."""
    d = dissent_score(report.arguments)
    st.markdown(f"**Bull vs Bear dissent: {d.score}/{DISSENT_MAX} ({d.label})**")
    st.progress(d.score / DISSENT_MAX, text=f"Dissent {d.score} of {DISSENT_MAX}: {d.label}")
    st.caption(
        f"Weighted verified points: {BULL} {d.bull:.0f}, {BEAR} {d.bear:.0f} (each point counts once per "
        f"citation, up to {MAX_CITES_COUNTED}). 0 means all the checked evidence backs one side; 100 means both sides have "
        "equally strong cases, so treat the call with extra caution."
    )


def _rounds(report: StockReport) -> list[tuple[str, list[Argument]]]:
    """Split the arguments into opening cases and rebuttals, in debate order."""
    return [
        ("Round 1: opening cases", [a for a in report.arguments if a.stance != REBUTTAL]),
        ("Round 2: rebuttals", [a for a in report.arguments if a.stance == REBUTTAL]),
    ]


def _render_rounds(report: StockReport) -> None:
    """Opening cases side by side, then rebuttals side by side."""
    facts = {f.id: f for f in report.facts}
    for title, group in _rounds(report):
        if not group:
            continue
        st.markdown(f"### {title}")
        for col, arg in zip(st.columns(len(group)), group, strict=True):
            with col:
                _render_argument(arg, facts, report)


def _render_red_team(report: StockReport) -> None:
    """What the Red-Team kept out and why (escaped: it quotes hostile items)."""
    st.markdown("### 🕵️ Red-Team: what was kept out, and why")
    if not report.red_team.points:
        st.caption("Nothing suspicious about this stock in the current feed.")
    for pt in report.red_team.points:
        st.markdown(f"- {escape_md(pt['text'])}")


def _render_dropped(report: StockReport) -> None:
    """Claims the fact-checker removed, shown so the reader can see the filter working."""
    if not report.citations.dropped:
        return
    st.markdown("### ✂️ Claims removed by the fact-checker")
    for d in report.citations.dropped:
        st.markdown(
            f"- *{escape_md(d['agent'])}*: {escape_md(d['text'])}  \n  ↳ removed: {escape_md(d['reason'])}"
        )


def render(run: DeskRun, report: StockReport) -> None:
    """Draw the debate tab."""
    st.header("Debate")
    _render_trace(run.usage.get("trace") or [])
    _render_dissent(report)
    _render_rounds(report)
    _render_red_team(report)
    _render_dropped(report)
