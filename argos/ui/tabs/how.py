"""How-it-works tab: static explanation of the pipeline and its safety design, plus a jargon buster."""

from __future__ import annotations

import streamlit as st

from argos.glossary import TERMS, Term, search
from argos.ui_safety import escape_md

GLOSSARY_SEARCH_LABEL = "Search a term"
GLOSSARY_SEARCH_HELP = "Type a word such as 'beta' or 'repo rate'; leave it empty to see every term."
GLOSSARY_SEARCH_MAX_CHARS = 60

HOW_IT_WORKS_MD = """
**Pipeline:** Mailroom (passage ids) → Security Gate (trust tiers, injection scan, hype & campaign
detection, severe-claim verification against market data) → Quarantined Reader (the only part that sees
raw text; outputs enum-typed facts with verbatim quotes) → Calculator (metrics in Python) → Debate
(Bull, Bear, Sceptic + Red-Team) → Fact-Checker (drops uncited claims and unsupported numbers) →
Confidence Engine (base rate + bounded, cited contributions, humility shrink, 20–80% cap) → Judge
(thesis, pre-mortem, invalidation) → Risk Manager (caps, drawdown control, stress tests) → Teacher.

**Why it is hard to fool:** raw text never reaches a decision-maker, the probability is never typed by an
LLM, and severe claims need a filing, a regulator or two credible outlets, plus a market reaction.

**How the page stays safe:** every headline, pasted item, source name, link and AI-written sentence is
escaped before display, links are only clickable if they are plain http(s), pasted items are size-limited,
and re-runs are rate-limited to protect the shared AI quota.
"""


def _term_md(term: Term) -> str:
    """One glossary entry: the term in bold, its English definition, then the Hindi on a new line."""
    return f"**{escape_md(term.name)}**: {escape_md(term.definition)}  \n*हिंदी:* {escape_md(term.hindi)}"


def _render_jargon_buster() -> None:
    """Searchable glossary of every term Argos uses, in plain English and Hindi."""
    with st.expander(f"📖 Jargon buster ({len(TERMS)} terms)"):
        query = st.text_input(
            GLOSSARY_SEARCH_LABEL, max_chars=GLOSSARY_SEARCH_MAX_CHARS, help=GLOSSARY_SEARCH_HELP
        )
        matches = search(query)
        if not matches:
            st.caption(f"No term matches “{escape_md(query)}”. Try a shorter word.")
        for term in matches:
            st.markdown(_term_md(term))


def render() -> None:
    """Draw the how-it-works tab."""
    st.header("How it works")
    st.markdown(HOW_IT_WORKS_MD)
    _render_jargon_buster()
