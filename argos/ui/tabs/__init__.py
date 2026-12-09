"""The six result tabs; each module renders one tab and owns nothing else."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from argos.pipeline import DeskRun
from argos.ui.tabs import debate, evidence, gate, how, portfolio, verdict

TAB_LABELS = [
    "🧑‍⚖️ Verdict",
    "🗣️ Debate",
    "🛡️ Security gate",
    "📊 Portfolio & risk",
    "📚 Evidence",
    "ℹ️ How it works",
]


def render_tabs(run: DeskRun, focus: str, mode: str, close: pd.DataFrame, prev: dict[str, float]) -> None:
    """Lay out every tab in order."""
    t_verdict, t_debate, t_gate, t_portfolio, t_evidence, t_how = st.tabs(TAB_LABELS)
    report = run.reports[focus]
    with t_verdict:
        verdict.render(report, focus, mode)
    with t_debate:
        debate.render(run, report)
    with t_gate:
        gate.render(run)
    with t_portfolio:
        portfolio.render(run, close, prev)
    with t_evidence:
        evidence.render(report)
    with t_how:
        how.render()
