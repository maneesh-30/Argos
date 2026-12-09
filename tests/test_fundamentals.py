"""Fundamentals become citable sentences, a scored contribution and debate points."""

from argos.data import fundamentals
from argos.evidence import EvidenceStore
from argos.models import Fact
from argos.scoring import profit_growth


def test_describe_writes_plain_factual_sentences():
    t = fundamentals.describe(
        "HDFCBANK.NS", {"earningsGrowth": 0.213, "revenueGrowth": -0.05, "trailingPE": 18.94}
    )
    assert "profit grew 21.3% year on year" in t and "revenue fell 5.0%" in t and "18.9 times" in t


def test_flat_growth_is_not_called_growth():
    assert "was flat" in fundamentals.describe("INFY.NS", {"earningsGrowth": 0.0})


def test_documents_are_market_data_with_a_yahoo_link():
    d = fundamentals.to_documents({"TCS.NS": {"earningsGrowth": 0.1}})[0]
    assert d.source_type == "market_data" and "finance.yahoo.com" in d.url and d.ticker == "TCS.NS"


def test_snapshot_loads_all_stocks():
    assert len(fundamentals.load_snapshot()) == 12


def test_profit_growth_is_parsed_from_the_cited_fact():
    f = Fact(
        "F1",
        "d#p0",
        "d",
        "TCS's quarterly profit fell 4.0% year on year.",
        "earnings",
        -1,
        0.5,
        0.95,
        source=fundamentals.SOURCE,
    )
    g, cited = profit_growth([f])
    assert g == -0.04 and cited is f


def test_fundamentals_reach_the_debate_and_the_waterfall(desk_run):
    rep = desk_run.reports["HDFCBANK.NS"]
    texts = [p["text"] for a in rep.arguments for p in a.points]
    assert any(t.startswith("Fundamentals:") or t.startswith("Valuation check:") for t in texts)
    assert any("fundamentals" in c.label for c in rep.forecast.contributions)


def test_gate_trusts_genuine_yahoo_statistics(desk_run):
    store: EvidenceStore = desk_run.store
    fund = [did for did in desk_run.verdicts if did.startswith("fund-")]
    assert fund and all(desk_run.verdicts[d].status == "accepted" for d in fund)
    assert store.doc(fund[0]).source == fundamentals.SOURCE
