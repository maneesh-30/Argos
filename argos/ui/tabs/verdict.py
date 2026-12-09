"""Verdict tab: the explanation in the chosen language, read-aloud, and the cited waterfall chart."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from argos.data.universe import name_of
from argos.models import Forecast
from argos.pipeline import StockReport
from argos.ui.format import CB_DOWN, CB_TOTAL, CB_UP, arrow, up_down
from argos.ui.sidebar import MODE_HINDI, MODE_RIYA
from argos.ui_safety import escape_md, js_string, sanitize_rich

LANG_HINDI, LANG_ENGLISH = "hi-IN", "en-IN"
LISTEN_HEIGHT = 45
CHART_HEIGHT = 420
Y_PADDING_PP = 12  # head-room above/below the base and final bars so their labels stay visible
CONNECTOR_COLOR = "#888"
NO_CITE = "rule"  # a contribution with no citation comes from a scoring rule


def _render_explanation(report: StockReport, mode: str) -> None:
    """The text for the chosen audience; LLM-written text is always sanitised."""
    if mode == MODE_RIYA:
        st.markdown(sanitize_rich(report.riya))
    elif mode == MODE_HINDI:
        st.markdown(sanitize_rich(report.hindi))
    else:
        st.markdown(sanitize_rich(report.forecast.thesis))
        st.caption(
            f"Thesis written by: {escape_md(report.thesis_author)}. The probability itself is computed by the "
            f"scoring engine, never typed by a language model."
        )


def _listen_html(speak: str, lang: str) -> str:
    """Text goes in as a JSON string literal inside <script>, never into an HTML attribute (no XSS)."""
    return f"""<button id="argos-listen" type="button" aria-label="Listen: read this summary aloud"
            style="padding:6px 12px;border-radius:8px;border:1px solid #999;cursor:pointer;font-size:15px">
            🔊 Listen</button>
            <script>
            document.getElementById("argos-listen").addEventListener("click", function () {{
              var u = new SpeechSynthesisUtterance({js_string(speak)}); u.lang = {js_string(lang)};
              speechSynthesis.cancel(); speechSynthesis.speak(u);
            }});
            </script>"""


def _render_listen(report: StockReport, mode: str) -> None:
    """Read-aloud button for low-literacy and visually impaired users, in the chosen language."""
    hindi = mode == MODE_HINDI
    speak = report.hindi.replace("**", "") if hindi else report.speech
    html = _listen_html(speak, LANG_HINDI if hindi else LANG_ENGLISH)
    if hasattr(st, "iframe"):  # Streamlit >= 1.52: same sandboxed iframe, plus an accessible name
        st.iframe(html, height=LISTEN_HEIGHT, alt="Read-aloud button for the summary")
    else:
        components.html(html, height=LISTEN_HEIGHT)


def _render_bullets(title: str, items: list[str]) -> None:
    """A heading and a sanitised bullet list."""
    st.markdown(f"### {title}")
    for item in items:
        st.markdown(f"- {sanitize_rich(item)}")


def _bar_text(values: list[float]) -> list[str]:
    """Totals as percentages, steps as signed changes with a direction symbol (not colour alone)."""
    last = len(values) - 1
    return [f"{v:.0f}%" if i in (0, last) else f"{arrow(v)} {v:+.1f}" for i, v in enumerate(values)]


def _waterfall(fc: Forecast, focus: str) -> go.Figure:
    """Base rate plus each cited contribution, ending at the final probability."""
    labels = ["Base rate"] + [c.label for c in fc.contributions] + ["Final"]
    vals = [fc.base_rate * 100] + [c.delta for c in fc.contributions] + [fc.probability * 100]
    title = f"Why {name_of(focus)} is at {fc.probability:.0%}: base rate plus each cited factor (percentage points)"
    fig = go.Figure(
        go.Waterfall(
            orientation="v",
            measure=["absolute"] + ["relative"] * len(fc.contributions) + ["total"],
            x=labels,
            y=vals,
            text=_bar_text(vals),
            textposition="outside",
            connector={"line": {"color": CONNECTOR_COLOR}},
            increasing={"marker": {"color": CB_UP}},
            decreasing={"marker": {"color": CB_DOWN}},
            totals={"marker": {"color": CB_TOTAL}},
        )
    )
    low, high = min(vals[0], vals[-1]) - Y_PADDING_PP, max(vals[0], vals[-1]) + Y_PADDING_PP
    fig.update_layout(
        title=title,
        height=CHART_HEIGHT,
        yaxis_title="% chance of beating Nifty 50",
        margin=dict(t=50, b=10),
        yaxis=dict(range=[low, high]),
    )
    return fig


def _chart_table(fc: Forecast) -> pd.DataFrame:
    """The same numbers as the chart, for screen readers and anyone who prefers a table."""
    first = {
        "Step": "Base rate",
        "Change (pp)": "",
        "Direction": "",
        "Running total": f"{fc.base_rate:.0%}",
        "Evidence": "",
    }
    steps = [
        {
            "Step": c.label,
            "Change (pp)": f"{c.delta:+.1f}",
            "Direction": up_down(c.delta),
            "Running total": "",
            "Evidence": ", ".join(c.cites) or NO_CITE,
        }
        for c in fc.contributions
    ]
    last = {
        "Step": "Final",
        "Change (pp)": "",
        "Direction": "",
        "Running total": f"{fc.probability:.0%}",
        "Evidence": "",
    }
    return pd.DataFrame([first] + steps + [last])


def _render_chart(fc: Forecast, focus: str) -> None:
    """Chart plus a text summary and a table, so the chart is never the only way to get the numbers."""
    st.plotly_chart(_waterfall(fc, focus), width="stretch")
    st.caption(
        f"Chart summary: starts at a base rate of {fc.base_rate:.0%}, "
        + "; ".join(
            f"{escape_md(c.label)} {up_down(c.delta)} {abs(c.delta):.1f} pp" for c in fc.contributions
        )
        + f"; final {fc.probability:.0%}. Blue bars (▲) push the chance up, orange bars (▼) pull it down."
    )
    with st.expander("Chart as text: table of the same numbers"):
        st.dataframe(_chart_table(fc), hide_index=True, width="stretch")
    st.caption(
        "Each bar cites its evidence: "
        + "; ".join(
            f"{escape_md(c.label)} → {escape_md(', '.join(c.cites) or NO_CITE)}" for c in fc.contributions
        )
    )


def render(report: StockReport, focus: str, mode: str) -> None:
    """Explanation on the left, chart on the right."""
    st.header("Verdict")
    left, right = st.columns([3, 2])
    with left:
        _render_explanation(report, mode)
        _render_listen(report, mode)
        _render_bullets("Pre-mortem: how this call could be wrong", report.forecast.premortem)
        _render_bullets("Invalidation triggers", report.forecast.invalidation)
    with right:
        _render_chart(report.forecast, focus)
