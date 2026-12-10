"""Decides when to run the desk: on first load, on a stock change, or on a rate-limited manual re-run."""

from __future__ import annotations

import streamlit as st

from argos.pipeline import DeskRun, run_desk
from argos.ui import state
from argos.ui.data import DeskData, to_document
from argos.ui.sidebar import SidebarChoice

RUN_HELP = "Runs the full desk again with the current feed. Limited to once every few seconds."
RUN_STATUS = "Running the desk…"
STEPS = ("Reading sources", "Security gate", "Debate", "Fact-check", "Judge", "Portfolio")
KEPT_OUT = {"blocked", "unverified", "contradicted"}  # gate statuses that keep a document out of the analysis
LIVE_MARKER = "live"  # appears in the news source line only when live feeds were reached


def _step_details(run: DeskRun) -> list[str]:
    """One short, factual line per pipeline step, read from the finished run."""
    kept_out = sum(v.status in KEPT_OUT for v in run.verdicts.values())
    reports = run.reports.values()
    checked = sum(r.citations.checked for r in reports)
    dropped = sum(len(r.citations.dropped) for r in reports)
    holdings = sum(w > 0 for w in run.portfolio.weights.values())
    return [
        f"{len(run.verdicts)} documents read",
        f"{kept_out} kept out",
        f"{sum(len(r.arguments) for r in reports)} arguments across {len(run.reports)} stocks",
        f"{checked} citations checked, {dropped} dropped",
        f"{len(run.reports)} forecasts written",
        f"{holdings} paper holdings proposed",
    ]


def _show_steps(run: DeskRun) -> None:
    """Tick off every step once the run has finished (the pipeline reports no per-stage progress)."""
    for step, detail in zip(STEPS, _step_details(run), strict=True):
        st.write(f"✅ {step}: {detail}")


def _done_label(run: DeskRun) -> str:
    """Final status line: wall time and how many model calls the run spent."""
    return f"Done in {run.seconds:.1f} s · {run.usage.get('llm_calls', 0)} AI calls"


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
    with st.status(RUN_STATUS, expanded=True) as status:
        st.write(" → ".join(STEPS))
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
        _show_steps(run)
        status.update(label=_done_label(run), state="complete", expanded=False)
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
