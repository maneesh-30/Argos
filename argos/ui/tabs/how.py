"""How-it-works tab: static explanation of the pipeline and its safety design."""

from __future__ import annotations

import streamlit as st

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


def render() -> None:
    """Draw the how-it-works tab."""
    st.header("How it works")
    st.markdown(HOW_IT_WORKS_MD)
