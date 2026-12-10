"""Sidebar controls: which stock, how to explain it, and which reasoning engine is answering."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from argos import DISCLAIMER
from argos.data.universe import UNIVERSE, name_of
from argos.llm import LLM
from argos.ui.data import clear_caches

MODE_RIYA = "Riya mode (beginner)"
MODE_ANALYST = "Analyst mode"
MODE_HINDI = "हिंदी"
MODE_TAMIL = "தமிழ்"
MODE_TELUGU = "తెలుగు"
MODES = [MODE_RIYA, MODE_ANALYST, MODE_HINDI, MODE_TAMIL, MODE_TELUGU]

STOCK_HELP = "The NSE stock to analyse. Changing it re-runs the desk for that stock."
MODE_HELP = (
    "Riya mode: plain English for first-time investors. Analyst mode: the judge's full "
    "thesis. हिंदी: the beginner summary in Hindi. The read-aloud button follows this choice."
)
LARGE_TEXT_HELP = "Makes all text on the page bigger and easier to read."
REFRESH_HELP = "Clear the 30-minute cache and fetch prices and news again."


@dataclass
class SidebarChoice:
    """What the user picked, passed down explicitly instead of read back from widgets."""

    focus: str
    mode: str
    llm: LLM
    large_text: bool = False


def _code_span(text: str) -> str:
    """Markdown escapes show literally inside a code span, so only backticks (which could close the span) are removed."""
    return text.replace("`", "")


def _render_engine(llm: LLM) -> None:
    """Name the provider and models, so a reader knows which AI (if any) wrote the text."""
    st.markdown(
        f"**Reasoning engine:** `{_code_span(llm.provider)}`  \n"
        f"Reader: `{_code_span(llm.models['reader'])}` · Judge: `{_code_span(llm.models['judge'])}`"
    )


def render_sidebar() -> SidebarChoice:
    """Draw the sidebar and return the user's choices."""
    with st.sidebar:
        st.markdown("## 👁️ Argos")
        st.caption("The hundred-eyed research desk that can't be fooled.")
        focus = st.selectbox(
            "Stock", list(UNIVERSE), format_func=lambda t: f"{name_of(t)} ({t})", help=STOCK_HELP
        )
        mode = st.radio("Explain it", MODES, index=0, help=MODE_HELP)
        large_text = st.toggle("🔍 Large text", value=False, help=LARGE_TEXT_HELP)
        llm = LLM()
        _render_engine(llm)
        if st.button("🔄 Refresh live data", help=REFRESH_HELP):
            clear_caches()
        st.divider()
        st.caption(DISCLAIMER)
    return SidebarChoice(focus=str(focus), mode=str(mode), llm=llm, large_text=bool(large_text))
