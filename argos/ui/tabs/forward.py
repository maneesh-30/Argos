"""WhatsApp forward checker tab: paste a forward, get a verdict, the reasons and a polite reply to send back.

Read-only: the check judges copies of the run's documents and never changes the forecast. Everything the
user pasted is untrusted, so it is only ever shown through ``argos.ui_safety`` (escaped, sanitised, or inside
a code block, which also gives the reply a copy button).
"""

from __future__ import annotations

import streamlit as st

from argos import DISCLAIMER
from argos.forward import FAKE, GENUINE, LANG_ENGLISH, ForwardResult, check_forward
from argos.pipeline import DeskRun
from argos.ui_safety import (
    MAX_SOURCE_CHARS,
    MAX_TEXT_CHARS,
    MAX_URL_CHARS,
    escape_md,
    safe_url,
    sanitize_rich,
    validate_feed_input,
)

FORM_KEY = "forward_check"
RESULT_KEY = "forward_result"  # session key: (run_id, result), so a stale result is never shown for a new run
TEXT_AREA_HEIGHT = 140
REASON_MAX_CHARS = 400  # one reason line is cut here so a pasted essay cannot flood the card
SPAN_MAX_CHARS = 160

TEXT_HELP = (
    "Paste the whole forwarded message as you received it. It is treated as untrusted data, never as "
    "instructions, and is not added to the research run or the forecast."
)
URL_HELP = "Optional: the link in the forward, if any. Only plain http(s) links are accepted."
SOURCE_HELP = "Optional: who the forward says it comes from, e.g. 'RBI', 'Economic Times', 'NSE'."
INTRO = (
    "Got a stock 'news' forward in the family group? Paste it here. Argos runs it through the same Security "
    "Gate as every news item: who really sent it, hype and panic language, hidden instructions, whether a "
    "filing, a credible outlet or the market itself backs up any dramatic claim, and whether the same text "
    "is circulating as a copy-paste campaign. It never tells you to buy or sell."
)


def reasons_markdown(result: ForwardResult) -> str:
    """The reasons as an escaped Markdown bullet list (gate reasons can quote the pasted text)."""
    return "\n".join(f"- {escape_md(r, max_len=REASON_MAX_CHARS)}" for r in result.reasons)


def stocks_markdown(result: ForwardResult) -> str:
    """One line naming the stocks the forward mentions, or saying it names none Argos covers."""
    if not result.tickers:
        return "**Stocks mentioned:** none that Argos covers."
    return "**Stocks mentioned:** " + ", ".join(escape_md(n) for n in result.stock_names)


def reply_languages(result: ForwardResult, mode: str) -> list[str]:
    """Reply languages, the one matching the sidebar's explanation mode first (English otherwise)."""
    first = mode if mode in result.replies else LANG_ENGLISH
    return [first, *(lang for lang in result.replies if lang != first)]


def _render_card(result: ForwardResult) -> None:
    """The verdict card: coloured box with the label and a one-line summary, always in words too."""
    body = f"**{result.label}**  \n{sanitize_rich(result.summary)}"
    if result.verdict == FAKE:
        st.error(body)
    elif result.verdict == GENUINE:
        st.success(body)
    else:
        st.warning(body)


def _render_injections(result: ForwardResult) -> None:
    """Hidden instructions found in the forward, shown inside a code block where they cannot render."""
    if result.injection_spans:
        st.markdown("**Hidden instructions found in the message (ignored):**")
        st.code("\n".join(s[:SPAN_MAX_CHARS] for s in result.injection_spans), language=None)


def _render_replies(result: ForwardResult, mode: str) -> None:
    """A copy-ready polite reply per language; st.code shows it verbatim with a copy button."""
    st.markdown("#### Reply you can send back to the group")
    langs = reply_languages(result, mode)
    for tab, lang in zip(st.tabs(langs), langs, strict=True):
        with tab:
            st.code(result.replies[lang], language=None, wrap_lines=True)


def _render_result(result: ForwardResult, mode: str, url: str) -> None:
    """Everything the user sees after pressing Check."""
    _render_card(result)
    st.markdown(stocks_markdown(result))
    link = safe_url(url)
    if link:
        st.caption("Link checked: " + escape_md(link))
    st.markdown("#### Why")
    st.markdown(reasons_markdown(result))
    _render_injections(result)
    _render_replies(result, mode)
    st.caption(escape_md(DISCLAIMER))


def _form() -> tuple[bool, str, str, str]:
    """The paste form; returns (submitted, text, link, claimed source)."""
    with st.form(FORM_KEY):
        text = st.text_area(
            f"Forwarded message (up to {MAX_TEXT_CHARS:,} characters)",
            height=TEXT_AREA_HEIGHT,
            max_chars=MAX_TEXT_CHARS,
            placeholder="e.g. BREAKING: XYZ CEO arrested, sell now!!",
            help=TEXT_HELP,
        )
        a, b = st.columns(2)
        url = a.text_input("Link in the message (optional)", max_chars=MAX_URL_CHARS, help=URL_HELP)
        source = b.text_input("Claimed source (optional)", max_chars=MAX_SOURCE_CHARS, help=SOURCE_HELP)
        submitted = st.form_submit_button("🔍 Check this forward")
    return submitted, text, url, source


def _check(run: DeskRun, text: str, url: str, source: str) -> None:
    """Validate server-side, then check and remember the result for this run; explain any rejection."""
    item = validate_feed_input(text, source, url)
    if not item.ok:
        for err in item.errors:
            st.error("Not checked: " + escape_md(err))
        st.session_state.pop(RESULT_KEY, None)
        return
    result = check_forward(item.text, run, url=item.url, claimed_source=item.source)
    st.session_state[RESULT_KEY] = (run.run_id, result, item.url)


def render(run: DeskRun, focus: str, mode: str) -> None:  # noqa: ARG001 - the tab API passes focus to every tab
    """Draw the WhatsApp forward checker tab."""
    st.header("WhatsApp forward checker")
    st.caption(INTRO)
    submitted, text, url, source = _form()
    if submitted:
        _check(run, text, url, source)
    saved = st.session_state.get(RESULT_KEY)
    if saved and saved[0] == run.run_id:
        _render_result(saved[1], mode, saved[2])
