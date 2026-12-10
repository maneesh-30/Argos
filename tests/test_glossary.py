"""The jargon buster: lookups, search and finding terms in a text."""

import pytest

from argos.glossary import TERMS, define, find_terms, lookup, search

REQUIRED = [
    "Probability",
    "Nifty 50",
    "Basis points",
    "Repo rate",
    "Brier score",
    "Calibration",
    "VaR",
    "Beta",
    "Drawdown",
    "Volatility",
    "Momentum",
    "P/E",
    "ROE",
    "Sector cap",
    "Paper trading",
    "Citation",
    "Prompt injection",
    "Pump and dump",
    "Trust tier",
    "Base rate",
    "Edge",
    "Stress test",
    "Pre-mortem",
    "Invalidation level",
    "Coin flip",
]


def test_every_required_term_is_present_with_english_and_hindi():
    assert len(TERMS) >= 25
    for name in REQUIRED:
        term = lookup(name)
        assert term is not None, name
        assert term.definition.endswith(".") and len(term.definition) < 140
        assert any("ऀ" <= ch <= "ॿ" for ch in term.hindi)


def test_lookup_ignores_case_and_accepts_aliases():
    assert lookup("value at risk") is lookup("VAR") is lookup("VaR")
    assert lookup("bps").name == "Basis points"
    assert lookup("not a term") is None


def test_define_returns_definition_and_raises_for_unknown():
    assert "RBI" in define("repo rate")
    with pytest.raises(KeyError):
        define("unobtainium")


def test_find_terms_in_text_whole_words_only():
    text = "The RBI cut the repo rate by 25 basis points; momentum and the Nifty 50 matter. Alphabetical."
    names = [t.name for t in find_terms(text)]
    assert {"Repo rate", "Basis points", "Momentum", "Nifty 50"} <= set(names)
    assert "Beta" not in names  # "Alphabetical" contains "beta" but not as a word


def test_find_terms_lists_each_once_in_glossary_order():
    names = [t.name for t in find_terms("beta BETA Beta, probability")]
    assert names == ["Probability", "Beta"]


def test_search_matches_names_and_definitions():
    assert [t.name for t in search("brier")] == ["Brier score"]
    assert any(t.name == "Pump and dump" for t in search("scam"))
    assert len(search("")) == len(TERMS) and search("zzzz") == []


def test_names_are_unique():
    names = [t.name.casefold() for t in TERMS]
    assert len(names) == len(set(names))
