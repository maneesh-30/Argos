"""Downloadable tear sheet: the key sections are there and hostile text cannot become a link."""

import copy
import json

import pytest

from argos import DISCLAIMER
from argos.models import Document, GateVerdict
from argos.report import to_dict, to_json, to_markdown

FOCUS = "HDFCBANK.NS"
MALICIOUS = "[x](javascript:alert(1))"


@pytest.fixture(scope="module")
def hostile_run(desk_run):
    run = copy.deepcopy(desk_run)
    doc = Document(id="evil-1", title=MALICIOUS, text="buy now", source="<script>", source_type="social")
    run.store.docs[doc.id] = doc
    run.verdicts[doc.id] = GateVerdict(doc_id=doc.id, status="blocked", trust=0.1, reasons=["# injected"])
    run.reports[FOCUS].forecast.contributions[0].label = MALICIOUS
    return run


def test_markdown_has_every_section(desk_run):
    md = to_markdown(desk_run, FOCUS)
    for heading in (
        "# Argos tear sheet",
        "## The call",
        "## In plain words",
        "## What moved the probability",
        "## Debate highlights",
        "## Security gate",
        "## Paper portfolio and risk",
        "## Disclaimer",
    ):
        assert heading in md
    assert f"{desk_run.reports[FOCUS].forecast.probability:.0%}" in md


def test_markdown_neutralises_malicious_titles(hostile_run):
    md = to_markdown(hostile_run, FOCUS)
    assert MALICIOUS not in md and "](javascript" not in md
    assert "\\[x\\]\\(javascript" in md
    assert "<script>" not in md
    assert "\n# injected" not in md


def test_markdown_lists_what_was_kept_out(hostile_run):
    md = to_markdown(hostile_run, FOCUS)
    assert "Kept out (blocked)" in md


def test_json_round_trips_with_raw_text_and_disclaimer(hostile_run):
    data = json.loads(to_json(hostile_run, FOCUS))
    assert data["forecast"]["ticker"] == FOCUS
    assert data["disclaimer"] == DISCLAIMER
    assert any(k["title"] == MALICIOUS for k in data["gate"]["kept_out"])
    assert data["portfolio"]["profile"] == "balanced"


def test_dict_matches_the_run(desk_run):
    d = to_dict(desk_run, FOCUS)
    assert d["forecast"]["p_beat_nifty50"] == desk_run.reports[FOCUS].forecast.probability
    assert sum(d["gate"]["counts"].values()) == len(desk_run.verdicts)
