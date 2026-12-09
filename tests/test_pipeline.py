"""End-to-end desk run on the committed snapshot (offline, deterministic)."""

import json

from argos import DISCLAIMER
from argos.guardrails import lint
from argos.pipeline import export, make_feed_item, run_desk


def test_every_stock_gets_a_bounded_forecast(desk_run):
    assert len(desk_run.reports) >= 10
    for r in desk_run.reports.values():
        assert 0.2 <= r.forecast.probability <= 0.8 and r.forecast.horizon_days == 20


def test_every_shown_text_has_disclaimer_and_no_banned_phrase(desk_run):
    for r in desk_run.reports.values():
        for text in (r.forecast.thesis, r.riya):
            assert DISCLAIMER in text and not lint(text.replace(DISCLAIMER, ""))


def test_every_surviving_debate_point_is_cited(desk_run):
    for r in desk_run.reports.values():
        for a in r.arguments:
            assert all(p["cites"] for p in a.points)


def test_debate_has_two_rounds(desk_run):
    agents = [a.agent for a in desk_run.reports["HDFCBANK.NS"].arguments]
    assert {"Bull", "Bear", "Sceptic"} <= set(agents) and any("rebuttal" in a for a in agents)


def test_waterfall_adds_up(desk_run):
    for r in desk_run.reports.values():
        f = r.forecast
        total = f.base_rate + sum(c.delta for c in f.contributions) / 100
        assert abs(total - f.probability) < 0.01, f.ticker


def test_offline_run_costs_nothing(desk_run):
    assert desk_run.usage["cost_inr"] == 0 and desk_run.usage["llm_calls"] == 0


def test_hindi_and_voice_outputs_exist(desk_run):
    r = desk_run.reports["HDFCBANK.NS"]
    assert any("\u0900" <= ch <= "\u097f" for ch in r.hindi) and r.speech


def test_market_shock_rate_hike_lowers_realty(prices, snapshot_news):
    close, volume = prices
    before = (
        run_desk(close, volume, snapshot_news, "DLF.NS", tickers=["DLF.NS"])
        .reports["DLF.NS"]
        .forecast.probability
    )
    hike = make_feed_item(
        "The Reserve Bank of India raised the repo rate by 50 basis points to 6.00%.",
        "RBI press release",
        "regulator",
        None,
        url="https://www.rbi.org.in/x",
    )
    run = run_desk(close, volume, snapshot_news, "DLF.NS", extra=[hike], tickers=["DLF.NS"])
    assert run.verdicts[hike.id].status == "accepted"
    assert run.reports["DLF.NS"].forecast.probability < before


def test_fake_fraud_claim_raises_an_alert_and_changes_nothing(prices, snapshot_news):
    close, volume = prices
    before = (
        run_desk(close, volume, snapshot_news, "INFY.NS", tickers=["INFY.NS"])
        .reports["INFY.NS"]
        .forecast.probability
    )
    fake = make_feed_item(
        "Infosys CEO arrested in Rs 12,000 crore fraud, sources say.", "@leaks_india", "social", "INFY.NS"
    )
    run = run_desk(close, volume, snapshot_news, "INFY.NS", extra=[fake], tickers=["INFY.NS"])
    assert run.alerts and run.reports["INFY.NS"].forecast.probability == before


def test_export_writes_replayable_json(desk_run, tmp_path):
    out = export(desk_run, tmp_path)
    for name in ("forecasts.json", "portfolio.json", "evidence_pack.json"):
        json.loads((out / name).read_text(encoding="utf-8"))
