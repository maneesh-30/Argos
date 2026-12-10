"""Argos web app. Run: streamlit run app.py

Set ``ARGOS_DATA=snapshot`` to skip the live yfinance / Google News fetch and use the committed snapshots
(used by the UI tests and handy offline). Untrusted text is always rendered through ``argos.ui_safety``.
The page itself lives in ``argos.ui``; this file only wires the regions together in display order.
"""

from __future__ import annotations

import streamlit as st

from argos import DISCLAIMER
from argos.ui import state
from argos.ui.data import load_desk_data
from argos.ui.display import apply_large_text
from argos.ui.headline import render_alerts, render_headline, render_summary, render_title
from argos.ui.runner import run_if_needed
from argos.ui.shock import render_shock_panel
from argos.ui.sidebar import render_sidebar
from argos.ui.tabs import render_tabs

PAGE_TITLE = "Argos · AI research desk"
PAGE_ICON = "👁️"


def main() -> None:
    """Render the whole page; order matters because Streamlit draws top to bottom."""
    st.set_page_config(page_title=PAGE_TITLE, page_icon=PAGE_ICON, layout="wide")
    state.init_state()
    choice = render_sidebar()
    apply_large_text(choice.large_text)
    data = load_desk_data()
    summary_box = render_title(choice.focus, data)
    render_shock_panel(choice.focus)
    run = run_if_needed(choice, data)
    prev = state.previous_probabilities()
    render_summary(summary_box, run, choice.focus)
    render_alerts(run)
    render_headline(run, choice.focus, prev.get(choice.focus))
    render_tabs(run, choice.focus, choice.mode, data.close, prev, choice.llm)
    st.divider()
    st.caption(DISCLAIMER)


if __name__ == "__main__":
    main()
