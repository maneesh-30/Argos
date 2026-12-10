"""The result tabs; each module renders one tab and owns nothing else."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from argos.llm import LLM
from argos.pipeline import DeskRun
from argos.ui.tabs import ask, debate, evidence, forward, gate, how, ledger, portfolio, verdict

TABS_KEY = "result_tabs"  # a key makes the open tab survive the rerun a button inside it triggers
TAB_LABELS = [
    "🧑‍⚖️ Verdict",
    "💬 Ask Argos",
    "📲 Check a forward",
    "🗣️ Debate",
    "🛡️ Security gate",
    "📊 Portfolio & risk",
    "📒 Track record",
    "📚 Evidence",
    "ℹ️ How it works",
]


def render_tabs(
    run: DeskRun, focus: str, mode: str, close: pd.DataFrame, prev: dict[str, float], llm: LLM
) -> None:
    """Lay out every tab in order."""
    tabs = st.tabs(TAB_LABELS, key=TABS_KEY)
    report = run.reports[focus]
    with tabs[0]:
        verdict.render(report, focus, mode)
    with tabs[1]:
        ask.render(run, focus, mode, llm)
    with tabs[2]:
        forward.render(run, focus, mode)
    with tabs[3]:
        debate.render(run, report)
    with tabs[4]:
        gate.render(run)
    with tabs[5]:
        portfolio.render(run, close, prev)
    with tabs[6]:
        ledger.render(run, focus, close)
    with tabs[7]:
        evidence.render(report)
    with tabs[8]:
        how.render()
