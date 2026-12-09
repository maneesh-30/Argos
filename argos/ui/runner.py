"""Decides when to run the desk: on first load, on a stock change, or on a rate-limited manual re-run."""

from __future__ import annotations

import streamlit as st

from argos.pipeline import DeskRun, run_desk
from argos.ui import state
from argos.ui.data import DeskData, to_document
from argos.ui.sidebar import SidebarChoice

RUN_HELP = "Runs the full desk again with the current feed. Limited to once every few seconds."
RUN_SPINNER = "Security gate → reader → debate → fact-check → judge → risk manager…"
LIVE_MARKER = "live"  # appears in the news source line only when live feeds were reached


def _manual_rerun_allowed(clicked: bool) -> bool:
    """Honour the Run button unless the cooldown is active (the first run is never blocked)."""
    wait = state.cooldown_wait()
    if clicked and state.current_run() is not None and wait > 0:
        st.info(
            f"⏳ Please wait {wait:.0f} more second(s) before re-running: this protects the shared AI quota."
        )
        return False
    return clicked


def _execute(choice: SidebarChoice, data: DeskData) -> DeskRun:
    """Run the full pipeline with the user's feed items appended to the news."""
    previous = state.current_run()
    if previous is not None:
        state.remember_probabilities(previous)
    extra = [to_document(d) for d in state.feed()]
    with st.spinner(RUN_SPINNER):
        run = run_desk(
            data.close,
            data.volume,
            data.news_docs,
            choice.focus,
            extra=extra,
            llm=choice.llm,
            sources=[data.price_src, data.news_src],
            live_checks=LIVE_MARKER in data.news_src,
        )
    state.set_run(run)
    return run


def run_if_needed(choice: SidebarChoice, data: DeskData) -> DeskRun:
    """Draw the Run button and return the run to display, re-running only when something changed."""
    clicked = st.button("▶️ Run / Re-run analysis", type="primary", width="stretch", help=RUN_HELP)
    rerun = _manual_rerun_allowed(clicked)
    run = state.current_run()
    if rerun or run is None or run.focus != choice.focus:
        run = _execute(choice, data)
    return run
