"""Display preferences that help readers with low vision: a large-text mode."""

from __future__ import annotations

import streamlit as st

# A fixed stylesheet: no user data is ever interpolated into it, so it is safe to inject as HTML.
LARGE_TEXT_CSS = """<style>
html, body, [data-testid="stAppViewContainer"] { font-size: 120%; }
[data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] li,
[data-testid="stCaptionContainer"],
[data-testid="stMetricLabel"] p { font-size: 1.25rem; line-height: 1.6; }
[data-testid="stMetricValue"] { font-size: 2.6rem; }
</style>"""


def apply_large_text(enabled: bool) -> None:
    """Raise the base font size across the page when large-text mode is on; do nothing otherwise."""
    if enabled:
        st.markdown(LARGE_TEXT_CSS, unsafe_allow_html=True)
