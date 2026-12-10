"""Ask Argos tab: a beginner asks about the stock on screen and gets a short, cited, fact-checked answer.

All answering logic lives in ``argos.ask``; this module only collects the question, keeps a short
per-stock chat history in the session and renders every piece of text through ``argos.ui_safety``.
"""

from __future__ import annotations

from typing import cast

import streamlit as st

from argos.ask import MAX_QUESTION_CHARS, SOURCE_LLM, SUGGESTED_QUESTIONS, Answer, answer
from argos.llm import LLM
from argos.pipeline import DeskRun
from argos.ui.sidebar import MODE_ANALYST, MODE_RIYA
from argos.ui_safety import escape_md, sanitize_rich

HISTORY_PREFIX = "ask_history_"  # session-state key prefix; one history per stock
MAX_HISTORY = 6  # answers kept per stock and session
QUOTE_PREVIEW_CHARS = 260
SUGGESTION_COLUMNS = 3
QUESTION_HELP = (
    "Ask anything about this stock. Argos answers only from verified evidence, cites every sentence, "
    "and never tells you to buy or sell."
)
ENGINE_LABELS = {
    SOURCE_LLM: "a language model, then fact-checked",
    "rules": "Argos's rules (no language model)",
}
NON_ENGLISH_HINT = (
    "Answers are in English for now. You can type a few Hindi words too, e.g. *khatra* (risk), "
    "*kyun* (why), *RBI ne kya kaha*."
)


def _history_key(ticker: str) -> str:
    """Session-state key of one stock's chat history."""
    return HISTORY_PREFIX + ticker


def _history(ticker: str) -> list[Answer]:
    """This session's answers for one stock, oldest first."""
    return cast(list[Answer], st.session_state.setdefault(_history_key(ticker), []))


def _ask(question: str, run: DeskRun, focus: str, llm: LLM) -> None:
    """Answer one question and keep only the most recent answers."""
    hist = _history(focus)
    hist.append(answer(question, run.reports[focus], run, llm))
    del hist[:-MAX_HISTORY]


def _suggestion(focus: str) -> str | None:
    """Suggested-question buttons; returns the one clicked this rerun, if any."""
    st.markdown("**Try a question:**")
    cols = st.columns(SUGGESTION_COLUMNS)
    clicked = None
    for i, q in enumerate(SUGGESTED_QUESTIONS):
        if cols[i % SUGGESTION_COLUMNS].button(q, key=f"ask_suggest_{focus}_{i}", width="stretch"):
            clicked = q
    return clicked


def _typed(focus: str, name: str) -> str | None:
    """The labelled question box; returns the submitted question, if any."""
    with st.form(key=f"ask_form_{focus}", clear_on_submit=True):
        q = st.text_input(
            f"Your question about {name}",
            max_chars=MAX_QUESTION_CHARS,
            placeholder="e.g. Why only this probability? What did RBI say?",
            help=QUESTION_HELP,
        )
        sent = st.form_submit_button("Ask Argos")
    return q if sent else None


def _render_quotes(ans: Answer) -> None:
    """The evidence behind every citation, in an expander."""
    if not ans.quotes:
        return
    with st.expander(f"Cited evidence ({len(ans.quotes)})"):
        for q in ans.quotes:
            st.caption(
                f"**{escape_md(q.id)}** · {escape_md(q.source)} · “{escape_md(q.text, max_len=QUOTE_PREVIEW_CHARS)}”"
            )


def _render_answer(ans: Answer) -> None:
    """One question and its answer as chat bubbles."""
    with st.chat_message("user"):
        st.markdown(escape_md(ans.question))
    with st.chat_message("assistant"):
        if ans.message:
            st.markdown(sanitize_rich(ans.message))
        for s in ans.sentences:
            cites = ", ".join(s.cites)
            st.markdown(f"- {sanitize_rich(s.text)} {escape_md('[' + cites + ']')}")
        if ans.sentences:
            st.caption(f"Written by {escape_md(ENGINE_LABELS.get(ans.source, ans.source))}.")
        for note in ans.notes:
            st.caption(escape_md(note))
        _render_quotes(ans)


def render(run: DeskRun, focus: str, mode: str, llm: LLM) -> None:
    """Draw the Ask Argos tab for the stock on screen."""
    name = run.reports[focus].forecast.name
    st.header("Ask Argos")
    st.caption(
        f"Ask anything about {escape_md(name)} in this run. Every sentence of the answer cites this run's "
        "verified evidence and is fact-checked; Argos never gives buy or sell advice."
    )
    if mode not in (MODE_RIYA, MODE_ANALYST):
        st.caption(NON_ENGLISH_HINT)
    clicked, typed = _suggestion(focus), _typed(focus, name)  # both always drawn, so neither vanishes
    question = clicked or typed
    if question is not None:
        _ask(question, run, focus, llm)
    for ans in _history(focus):
        _render_answer(ans)
    if _history(focus):
        st.caption(escape_md(_history(focus)[-1].disclaimer))
