"""Track record tab: every run's calls are logged, then scored once their 20-trading-day window ends.

Live calls and the back-filled historical replay are shown separately and labelled, so a back-test is never
passed off as a live record. Both reports for the focus stock can be downloaded here.
"""

from __future__ import annotations

from typing import cast

import pandas as pd
import streamlit as st

from argos import ledger, report
from argos.ledger import LedgerSummary, ScoredEntry
from argos.pipeline import HORIZON_DAYS, DeskRun

LOGGED_RUNS_KEY = "ledger_logged_runs"  # run ids already appended this session
COIN_FLIP_BRIER = 0.25  # Brier score of always answering 50%
OPEN_PREFIX = "open"


def _log_once(run: DeskRun, close: pd.DataFrame) -> None:
    """Append this run's forecasts to the ledger the first time the tab sees it (reruns do nothing)."""
    logged = cast(set[str], st.session_state.setdefault(LOGGED_RUNS_KEY, set()))
    if run.run_id in logged:
        return
    try:
        added = ledger.append(ledger.entries_from_run(run, close))
    except OSError as exc:
        st.warning(f"Could not write the forecast ledger ({type(exc).__name__}); scores below may be stale.")
        return
    logged.add(run.run_id)
    if added:
        st.toast(f"Logged {added} new forecasts to the ledger.")


def _summary_text(s: LedgerSummary) -> str:
    """Plain-English headline, honest about small samples and about what Brier means."""
    if not s.n_resolved:
        return f"{s.n_total} calls recorded; none has reached its 20-trading-day window yet, so no score."
    hit = (
        "no directional calls yet"
        if s.hit_rate is None
        else f"{s.hits} of {s.n_directional} right ({s.hit_rate:.0%})"
    )
    brier = s.brier if s.brier is not None else COIN_FLIP_BRIER
    verdict = "better than" if brier < COIN_FLIP_BRIER else "no better than"
    return (
        f"{s.n_resolved} of {s.n_total} calls resolved. Directional calls: {hit}. "
        f"Brier score {brier:.3f} (lower is better; always saying 50% scores {COIN_FLIP_BRIER:.2f}), "
        f"so {verdict} a coin flip on this sample."
    )


def _render_metrics(s: LedgerSummary) -> None:
    """Three headline numbers; each is also in the sentence below, so nothing depends on the cards."""
    c = st.columns(3)
    c[0].metric("Resolved calls", f"{s.n_resolved} / {s.n_total}")
    c[1].metric("Hit rate (directional)", "-" if s.hit_rate is None else f"{s.hit_rate:.0%}")
    c[2].metric("Brier score", "-" if s.brier is None else f"{s.brier:.3f}")
    st.caption(_summary_text(s))


def _render_table(scored: list[ScoredEntry], title: str) -> None:
    """A table of calls, newest first; the dataframe shows text literally (no Markdown)."""
    if not scored:
        return
    st.markdown(f"#### {title}")
    df = pd.DataFrame([s.row() for s in scored]).iloc[::-1]
    st.dataframe(df, width="stretch", hide_index=True)


def _render_live(close: pd.DataFrame) -> None:
    """Calls recorded by real runs of the desk, open and resolved."""
    st.markdown("### Live calls (recorded by this app)")
    scored = ledger.score(ledger.load(), close)
    _render_metrics(ledger.summarize(scored))
    _render_table([s for s in scored if s.status.startswith(OPEN_PREFIX)], "Open")
    _render_table([s for s in scored if not s.status.startswith(OPEN_PREFIX)], "Resolved")


@st.cache_data(show_spinner=False)
def _historical_replay(close: pd.DataFrame) -> list[ScoredEntry]:
    """Back-filled calls scored against the price history; cached because neither changes within a session."""
    return ledger.score(ledger.seed_from_backtest(close), close)


def _render_history(close: pd.DataFrame) -> None:
    """The walk-forward back-test, scored the same way, labelled as a historical replay."""
    st.markdown("### Historical replay (backtest)")
    st.caption(
        "Not a live record: the same scoring rules applied to past prices, one date at a time, without "
        "seeing the future. It shows what the track record looks like while live calls are still open."
    )
    scored = _historical_replay(close)
    if not scored:
        st.caption(
            "No back-test file found (run scripts/backtest.py to create reports/backtest_forecasts.csv)."
        )
        return
    _render_metrics(ledger.summarize(scored))
    with st.expander("All historical replay calls"):
        _render_table(scored, "Historical replay (backtest)")


def _render_downloads(run: DeskRun, focus: str) -> None:
    """Tear sheet for the focus stock as Markdown and JSON."""
    st.markdown("### Download this report")
    left, right = st.columns(2)
    stem = f"argos_{focus.replace('.', '_')}_{run.run_id}"
    left.download_button(
        "⬇️ Tear sheet (Markdown)",
        report.to_markdown(run, focus),
        file_name=f"{stem}.md",
        mime="text/markdown",
        help="One page: the call, why, the debate, what the security gate kept out, portfolio and risk.",
    )
    right.download_button(
        "⬇️ Full data (JSON)",
        report.to_json(run, focus),
        file_name=f"{stem}.json",
        mime="application/json",
        help="The same content as structured data, including every item the gate kept out.",
    )


def render(run: DeskRun, focus: str, close: pd.DataFrame) -> None:
    """Draw the track-record tab."""
    st.header("📒 Track record")
    st.caption(
        f"Every run's calls are logged with the price and Nifty level they were made at, then scored "
        f"after {HORIZON_DAYS} trading days: a hit when the stock beat (or lagged) the Nifty as called. "
        f"Ledger file: {ledger.ledger_path().name} (kept outside the app's code)."
    )
    _log_once(run, close)
    _render_live(close)
    _render_history(close)
    _render_downloads(run, focus)
