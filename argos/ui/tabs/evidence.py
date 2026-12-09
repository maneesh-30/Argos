"""Evidence tab: every fact the agents could cite, and every computed metric, as plain tables."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from argos.data.market import fmt_metric
from argos.pipeline import StockReport
from argos.ui_safety import safe_url

POLARITY_LABELS = {1: "+ positive", -1: "− negative", 0: "0 neutral"}


def _facts_table(report: StockReport) -> pd.DataFrame:
    """Facts with their verbatim quote and passage id; only http(s) links are ever clickable."""
    return pd.DataFrame(
        [
            {
                "Id": f.id,
                "Topic": f.topic,
                "Polarity": POLARITY_LABELS[f.polarity],
                "Trust": f.trust,
                "Quote": f.quote,
                "Source": f.source,
                "Passage": f.passage_id,
                "URL": safe_url(f.url) or None,
            }
            for f in report.facts
        ]
    )


def _metrics_table(report: StockReport) -> pd.DataFrame:
    """Metrics computed in Python, with the ids the agents cite them by."""
    m = report.metrics
    return pd.DataFrame(
        [{"Id": f"M:{k}", "Metric": m.labels[k], "Value": fmt_metric(k, v)} for k, v in m.values.items()]
    )


def render(report: StockReport) -> None:
    """Draw the evidence tab."""
    st.header("Evidence")
    st.markdown("Every fact the agents could use, with the exact passage it came from.")
    st.dataframe(
        _facts_table(report),
        width="stretch",
        hide_index=True,
        column_config={"URL": st.column_config.LinkColumn()},
    )
    st.markdown("**Metrics (computed in Python from yfinance prices; the LLM never does arithmetic)**")
    st.dataframe(_metrics_table(report), width="stretch", hide_index=True)
