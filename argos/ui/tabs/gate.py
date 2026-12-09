"""Security gate tab: every feed item's verdict, most severe first, plus any injected instructions caught."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from argos.data.universe import name_of
from argos.guard.trust import TIERS
from argos.models import Document, GateVerdict
from argos.pipeline import DeskRun
from argos.ui.format import STATUS_BADGE, STATUS_ORDER

TITLE_PREVIEW_CHARS = 110


def _doc(run: DeskRun, did: str) -> Document:
    """Every verdict refers to a stored document; a missing one is a pipeline bug, so fail loudly."""
    doc = run.store.doc(did)
    if doc is None:
        raise KeyError(f"verdict for unknown document {did!r}")
    return doc


def _row(d: Document, v: GateVerdict) -> dict[str, Any]:
    """One table row; the dataframe renders text as plain text, so no markdown escaping is needed."""
    return {
        "Status": STATUS_BADGE[v.status],
        "About": name_of(d.ticker) if d.ticker else "Market",
        "Title": d.title[:TITLE_PREVIEW_CHARS],
        "Source": d.source,
        "Tier": TIERS.get(d.source_type, {}).get("label", d.source_type),
        "Trust": v.trust,
        "Hype": v.hype_score,
        "Why": " ".join(v.reasons),
        "Added by user": "yes" if d.user_added else "",
    }


def _verdict_table(run: DeskRun) -> pd.DataFrame:
    """All verdicts, sorted so blocked and contradicted items come first."""
    df = pd.DataFrame([_row(_doc(run, did), v) for did, v in run.verdicts.items()])
    return df.sort_values(by="Status", key=lambda s: s.map(STATUS_ORDER))


def _render_injections(run: DeskRun) -> None:
    """Show the exact injected spans in a code block, where they cannot render as markdown."""
    spans = [v.injection_spans for v in run.verdicts.values() if v.injection_spans]
    if not spans:
        return
    st.markdown("### Injected instructions detected (and ignored)")
    for item_spans in spans:
        st.code("\n".join(item_spans), language=None)


def render(run: DeskRun) -> None:
    """Draw the security gate tab."""
    st.header("Security gate")
    df = _verdict_table(run)
    counts = df["Status"].value_counts()
    st.caption(
        "Gate summary: " + ", ".join(f"{int(counts.get(s, 0))} {s.split(' ', 1)[1]}" for s in STATUS_ORDER)
    )
    st.dataframe(df, width="stretch", hide_index=True)
    _render_injections(run)
