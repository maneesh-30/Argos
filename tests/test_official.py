"""Official RSS sources (RBI, SEBI, NSE): parsing, universe mapping, window, dedupe, fallback, full trust.

No network: official._get is monkeypatched with fixtures shaped like the real feeds.
"""

from datetime import datetime, timedelta

import pytest

from argos.data import official
from argos.guard.trust import effective_tier, trust_of

NOW = datetime.now(official.IST)
RECENT = NOW - timedelta(days=2)
OLD = NOW - timedelta(days=45)


def rbi_xml() -> bytes:
    fmt = "%a, %d %b %Y %H:%M:%S"
    return (
        "﻿"
        + f"""<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>
<title>PRESS RELEASES FROM RBI</title><link>http://www.rbi.org.in</link>
<item><title><![CDATA[Monetary Policy Statement, 2026-27 Resolution of the Monetary Policy Committee]]></title>
<description><![CDATA[<table class="td"><tr><td><p>The MPC decided to keep the policy repo rate unchanged at 5.50 per cent.</p>
<p class="head">Press Release: 2026-2027/1600</p></td></tr></table>]]></description>
<link>https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=64000</link>
<pubDate>{RECENT.strftime(fmt)}</pubDate></item>
<item><title><![CDATA[Old release]]></title><description><![CDATA[<p>Too old.</p>]]></description>
<link>https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=63000</link>
<pubDate>{OLD.strftime(fmt)}</pubDate></item>
<item><title><![CDATA[Monetary Policy Statement, 2026-27 Resolution of the Monetary Policy Committee]]></title>
<description><![CDATA[<p>The MPC decided to keep the policy repo rate unchanged at 5.50 per cent.</p>]]></description>
<link>https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=64000</link>
<pubDate>{RECENT.strftime(fmt)}</pubDate></item>
</channel></rss>"""
    ).encode("utf-8")


def sebi_xml() -> bytes:
    d = RECENT.strftime("%d %b, %Y +0530")
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="no"?><rss version="2.0"><channel><ttl>60</ttl>
<title>SEBI RSS Feed</title><link>https://www.sebi.gov.in/sebirss.xml</link>
<item><title>Extension of timelines for compliance</title><description>Extension of timelines for compliance</description>
<link>https://www.sebi.gov.in/https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Extension_p.pdf</link>
<pubDate>{d}</pubDate></item>
<item><title>Settlement Order in the matter of ITC Limited</title><description>Settlement Order in the matter of ITC Limited</description>
<link>https://www.sebi.gov.in/enforcement/orders/dec-2026/settlement-order_106160.html</link><pubDate>{d}</pubDate></item>
<item><title>Order in the matter of ITC Hotels Limited</title><description>Order in the matter of ITC Hotels Limited</description>
<link>https://www.sebi.gov.in/enforcement/orders/dec-2026/order_106161.html</link><pubDate>{d}</pubDate></item>
</channel></rss>""".encode()


def nse_xml() -> bytes:
    d, o = RECENT.strftime("%d-%b-%Y %H:%M:%S"), OLD.strftime("%d-%b-%Y %H:%M:%S")
    item = (
        "<item><title>{t}</title><link>{l}</link><description>{x}</description><pubDate>{p}</pubDate></item>"
    )
    items = [
        item.format(
            t="HDFC Bank Limited",
            p=d,
            l="https://nsearchives.nseindia.in/corporate/HDFCBANK3_09122026160728_Postal_Ballot.pdf",
            x="HDFC Bank Limited has informed the Exchange regarding Notice of Postal Ballot "
            "|SUBJECT: Shareholders meeting",
        ),
        item.format(
            t="Tata Consultancy Services Limited",
            p=d,
            l="https://nsearchives.nseindia.in/corporate/TCS_CORPCS_09122026112958_PR.pdf",
            x="Tata Consultancy Services Limited has informed the Exchange about a press release "
            "|SUBJECT: Updates",
        ),
        item.format(
            t="ITC Hotels Limited",
            p=d,
            l="https://nsearchives.nseindia.in/corporate/ITCHOTELS_1.pdf",
            x="ITC Hotels Limited has informed the Exchange |SUBJECT: General Updates",
        ),
        item.format(
            t="R Systems International Limited",
            p=d,
            l="https://nsearchives.nseindia.in/corporate/RSYSTEMSPJ_1.pdf",
            x="Significant increase in volume |SUBJECT: Spurt in Volume",
        ),
        item.format(
            t="Infosys Limited",
            p=o,
            l="https://nsearchives.nseindia.in/corporate/INFY_old.pdf",
            x="Infosys Limited has informed the Exchange |SUBJECT: Updates",
        ),
    ]
    return (
        '<rss xmlns:atom="http://www.w3.org/2005/Atom" version="2.0"><channel>'
        "<title>NSE News - Latest Announcements</title>" + "".join(items) + "</channel></rss>"
    ).encode("utf-8")


FIXTURES = {
    official.FEEDS["rbi"]["url"]: rbi_xml,
    official.FEEDS["sebi"]["url"]: sebi_xml,
    official.FEEDS["nse"]["url"]: nse_xml,
}


@pytest.fixture
def feeds(monkeypatch):
    monkeypatch.setattr(official, "_get", lambda url: FIXTURES[url]())


@pytest.fixture
def offline(monkeypatch):
    def refuse(url):
        raise ConnectionError("403 Forbidden")

    monkeypatch.setattr(official, "_get", refuse)


def test_symbol_ticker_mapping():
    assert official.symbol_of("HDFCBANK.NS") == "HDFCBANK" and official.ticker_of("HDFCBANK") == "HDFCBANK.NS"
    assert official.ticker_of(official.symbol_of("TCS.NS")) == "TCS.NS"
    tickers = list(official.UNIVERSE)
    assert official.match_ticker("Infosys Limited", "", tickers) == "INFY.NS"
    assert official.match_ticker("Sun Pharmaceutical Industries Limited", "", tickers) == "SUNPHARMA.NS"
    assert official.match_ticker("Some Co", "https://x/corporate/SBIN_0912.pdf", tickers) == "SBIN.NS"
    assert official.match_ticker("ITC Hotels Limited", "https://x/corporate/ITCHOTELS_1.pdf", tickers) is None
    assert official.match_ticker("HDFC Life Insurance Company Limited", "", tickers) is None


def test_dates_from_each_feed_parse_as_ist():
    assert official.parse_date("Wed, 09 Dec 2026 18:30:00").utcoffset() == timedelta(hours=5, minutes=30)
    assert official.parse_date("09 Dec, 2026 +0530").day == 9
    assert official.parse_date("09-Dec-2026 23:05:24").hour == 23
    assert official.parse_date("not a date") is None


def test_rbi_is_regulator_recent_and_deduped(feeds):
    docs = official.fetch_rbi()
    assert len(docs) == 1  # old item dropped, repeat dropped
    d = docs[0]
    assert d.source_type == "regulator" and d.ticker is None and d.id.startswith("rbi-")
    assert d.url.startswith("https://www.rbi.org.in/") and "<" not in d.text
    assert "repo rate unchanged at 5.50 per cent" in d.text


def test_sebi_fixes_doubled_link_and_tags_only_exact_company(feeds):
    docs = {d.title: d for d in official.fetch_sebi()}
    assert (
        docs["Extension of timelines for compliance"].url
        == "https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Extension_p.pdf"
    )
    assert docs["Settlement Order in the matter of ITC Limited"].ticker == "ITC.NS"
    assert docs["Order in the matter of ITC Hotels Limited"].ticker is None
    assert all(d.source_type == "regulator" for d in docs.values())


def test_nse_keeps_only_universe_recent_items_on_exchange_domain(feeds):
    docs = official.fetch_nse(["HDFCBANK.NS", "TCS.NS", "INFY.NS", "ITC.NS"])
    assert sorted(d.ticker for d in docs) == ["HDFCBANK.NS", "TCS.NS"]  # Infosys item is 45 days old
    for d in docs:
        assert d.source_type == "exchange_filing" and d.url.startswith("https://nsearchives.nseindia.com/")
        assert "|SUBJECT" not in d.text and "Subject:" in d.text
    assert official.fetch_nse(["DLF.NS"]) == []


def test_every_official_document_keeps_full_trust(feeds):
    docs, note = official.fetch_official()
    assert docs and "live" in note
    for d in docs:
        assert effective_tier(d.source, d.source_type, d.url) == (d.source_type, None)
        assert trust_of(d.source_type) >= 0.9


def test_fetch_official_dedupes_across_calls(feeds):
    docs, _ = official.fetch_official()
    assert len({d.id for d in docs}) == len(docs)


def test_refused_feeds_return_empty_and_never_raise(offline, monkeypatch, tmp_path):
    assert official.fetch_rbi() == [] and official.fetch_sebi() == [] and official.fetch_nse() == []
    monkeypatch.setattr(official, "SNAPSHOT", tmp_path / "missing.json")
    docs, note = official.fetch_official()
    assert docs == [] and "snapshot" in note


def test_bot_page_instead_of_rss_counts_as_unavailable(monkeypatch):
    monkeypatch.setattr(official, "_get", lambda url: b"<html><body>Access Denied</body></html>")
    docs, status = official.fetch_live()
    assert docs == [] and all(s.startswith("unavailable") for s in status.values())


def test_snapshot_round_trip_and_fallback(feeds, monkeypatch, tmp_path):
    monkeypatch.setattr(official, "SNAPSHOT", tmp_path / "official.json")
    live, status = official.fetch_live()
    official.save_snapshot(live, status)
    back = official.load_snapshot()
    assert [d.to_dict() for d in back] == [d.to_dict() for d in live]
    assert all(d.ticker in (None, "TCS.NS") for d in official.load_snapshot(["TCS.NS"]))

    def nse_down(url):
        if "nseindia" in url:
            raise TimeoutError("timed out")
        return FIXTURES[url]()

    monkeypatch.setattr(official, "_get", nse_down)
    docs, note = official.fetch_official()
    assert any(d.id.startswith("nse-") for d in docs)  # NSE filled in from the snapshot
    assert "NSE announcements RSS: snapshot" in note and "RBI press releases RSS: live" in note


def test_committed_snapshot_is_real_and_trusted():
    docs = official.load_snapshot()
    assert docs, "snapshots/official.json should hold real feed items"
    for d in docs:
        assert d.id.split("-")[0] in official.FEEDS
        assert effective_tier(d.source, d.source_type, d.url) == (d.source_type, None)
