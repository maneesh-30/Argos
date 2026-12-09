"""Source trust: tiers, outlet names and the domain check (each check may only lower trust)."""

import pytest

from argos.guard.trust import (
    MIN_TRUST_TO_USE,
    TIERS,
    classify_outlet,
    domain_of,
    domain_tier,
    effective_tier,
    trust_of,
)


def test_tiers_are_ordered_from_regulator_to_anonymous():
    assert (
        trust_of("regulator")
        > trust_of("major_media")
        > trust_of("media")
        > trust_of("blog")
        > trust_of("social")
        > trust_of("anonymous")
    )


def test_unknown_tier_is_treated_as_anonymous():
    assert trust_of("made_up") == TIERS["anonymous"]["trust"]


def test_social_and_anonymous_never_clear_the_bar():
    assert trust_of("social") < MIN_TRUST_TO_USE and trust_of("anonymous") < MIN_TRUST_TO_USE


@pytest.mark.parametrize(
    "outlet,tier",
    [
        ("Reserve Bank of India", "regulator"),
        ("SEBI", "regulator"),
        ("NSE filing", "exchange_filing"),
        ("The Economic Times", "major_media"),
        ("Livemint", "major_media"),
        ("Reuters", "major_media"),
        ("Telegram channel", "social"),
        ("WhatsApp forward", "social"),
        ("Some Substack", "blog"),
        ("", "anonymous"),
        ("Unknown outlet", "anonymous"),
        ("Kotak Neo", "media"),
    ],
)
def test_classify_outlet(outlet, tier):
    assert classify_outlet(outlet) == tier


@pytest.mark.parametrize(
    "url,host",
    [
        ("https://www.rbi.org.in/Scripts/x.aspx", "rbi.org.in"),
        ("rbi.org.in/a", "rbi.org.in"),
        ("https://T.ME/chan", "t.me"),
        ("", ""),
    ],
)
def test_domain_of(url, host):
    assert domain_of(url) == host


@pytest.mark.parametrize(
    "url,tier",
    [
        ("https://www.rbi.org.in/press", "regulator"),
        ("https://www.nseindia.com/a", "exchange_filing"),
        ("https://www.livemint.com/x", "major_media"),
        ("https://x.com/someone/status/1", "social"),
        ("https://fake.blogspot.com/p", "social"),
        ("https://example.org/news", "media"),
        ("https://news.google.com/rss/articles/abc", None),
        ("", None),
    ],
)
def test_domain_tier(url, tier):
    assert domain_tier(url) == tier


def test_lookalike_domain_is_not_official():
    assert domain_tier("https://rbi.org.in.evil.example/press") == "media"
    assert domain_tier("https://nse-india-filings.blogspot.com/x") == "social"


def test_spoofed_regulator_on_telegram_is_downgraded():
    tier, why = effective_tier("RBI press release", "regulator", "https://t.me/rbi_updates")
    assert tier == "social" and "t.me" in why


def test_spoofed_filing_from_whatsapp_name_is_downgraded():
    tier, why = effective_tier("WhatsApp forward", "exchange_filing")
    assert tier == "social" and why


def test_domain_check_never_raises_trust():
    tier, why = effective_tier("random blog", "blog", "https://www.rbi.org.in/x")
    assert tier == "blog" and why is None


def test_genuine_official_link_keeps_its_tier():
    assert effective_tier("RBI", "regulator", "https://www.rbi.org.in/press") == ("regulator", None)
