"""Jargon buster: plain-English (and Hindi) one-liners for the words Argos uses.

Pure data and lookups, no Streamlit, so the How-it-works tab, the headline tooltips and the tests share
one source of truth.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache


@dataclass(frozen=True)
class Term:
    """One glossary entry: the term, a one-line definition, the same in Hindi, and other spellings."""

    name: str
    definition: str
    hindi: str
    aliases: tuple[str, ...] = field(default_factory=tuple)

    @property
    def spellings(self) -> tuple[str, ...]:
        """Every way the term may be written in a text."""
        return (self.name, *self.aliases)


TERMS: tuple[Term, ...] = (
    Term(
        "Probability",
        "How likely something is, from 0% (never) to 100% (certain).",
        "किसी बात के होने की संभावना, 0% (कभी नहीं) से 100% (पक्का) तक।",
        ("probabilities", "chance"),
    ),
    Term(
        "Nifty 50",
        "An index of 50 large Indian companies, used as 'the market' that each stock is compared against.",
        "भारत की 50 बड़ी कंपनियों का सूचकांक, जिसे तुलना के लिए 'पूरा बाज़ार' माना जाता है।",
        ("Nifty",),
    ),
    Term(
        "Basis points",
        "One hundredth of a percent: 100 basis points = 1%.",
        "प्रतिशत का सौवाँ हिस्सा: 100 बेसिस पॉइंट = 1%।",
        ("basis point", "bps"),
    ),
    Term(
        "Repo rate",
        "The interest rate at which the RBI lends to banks; it moves loan and deposit rates.",
        "वह ब्याज दर जिस पर RBI बैंकों को कर्ज़ देता है; इससे लोन और जमा की दरें बदलती हैं।",
        ("repo",),
    ),
    Term(
        "Brier score",
        "A score for probability forecasts: 0 is perfect, always saying 50% scores 0.25; lower is better.",
        "संभावना वाले अनुमानों का अंक: 0 सबसे अच्छा, हमेशा 50% कहने पर 0.25; कम अंक बेहतर है।",
        ("Brier",),
    ),
    Term(
        "Calibration",
        "Whether forecasts mean what they say: of calls made at 70%, about 7 in 10 should come true.",
        "क्या अनुमान अपनी बात पर खरे हैं: 70% वाले अनुमानों में से लगभग 10 में 7 सच होने चाहिए।",
        ("calibrated",),
    ),
    Term(
        "VaR",
        "Value at Risk: a loss that should be exceeded only on rare bad days, for example 1 day in 20.",
        "जोखिम पर मूल्य: ऐसा नुकसान जो केवल कुछ बुरे दिनों में पार हो, जैसे 20 में से 1 दिन।",
        ("value at risk",),
    ),
    Term(
        "Beta",
        "How much a stock tends to move when the market moves; above 1 means it swings more than the market.",
        "बाज़ार हिलने पर शेयर कितना हिलता है; 1 से ज़्यादा मतलब बाज़ार से ज़्यादा उतार-चढ़ाव।",
    ),
    Term(
        "Drawdown",
        "The fall from a previous high to a later low, in percent.",
        "पिछले ऊँचे स्तर से बाद के निचले स्तर तक की गिरावट, प्रतिशत में।",
        ("drawdowns",),
    ),
    Term(
        "Volatility",
        "How much a price jumps around; higher volatility means a less predictable price.",
        "कीमत कितनी ऊपर-नीचे होती है; ज़्यादा अस्थिरता मतलब कीमत का अनुमान कठिन।",
        ("volatile",),
    ),
    Term(
        "Momentum",
        "The tendency of recent risers to keep rising for a while, and recent fallers to keep falling.",
        "हाल में बढ़े शेयरों का कुछ समय और बढ़ते रहने (और गिरे शेयरों का गिरते रहने) का रुझान।",
    ),
    Term(
        "P/E",
        "Price-to-earnings: the share price divided by yearly profit per share, i.e. rupees paid per ₹1 of profit.",
        "कीमत-से-कमाई: शेयर की कीमत ÷ प्रति शेयर सालाना मुनाफ़ा, यानी ₹1 मुनाफ़े के लिए कितने रुपये।",
        ("P/E ratio", "price to earnings", "price-to-earnings"),
    ),
    Term(
        "ROE",
        "Return on equity: yearly profit as a percent of the shareholders' money in the company.",
        "इक्विटी पर रिटर्न: कंपनी में शेयरधारकों के पैसे के मुकाबले सालाना मुनाफ़ा, प्रतिशत में।",
        ("return on equity",),
    ),
    Term(
        "Sector cap",
        "A limit on how much of the portfolio can sit in one industry, so one bad sector cannot sink it.",
        "एक उद्योग में पोर्टफ़ोलियो का अधिकतम हिस्सा, ताकि एक खराब सेक्टर सब कुछ न डुबो दे।",
        ("sector caps", "sector limit"),
    ),
    Term(
        "Paper trading",
        "Pretend trades with no real money, used to test ideas safely.",
        "असली पैसे के बिना नकली सौदे, विचारों को सुरक्षित रूप से परखने के लिए।",
        ("paper trade", "paper trades", "paper portfolio"),
    ),
    Term(
        "Citation",
        "A pointer to the exact source (a quote or a computed number) that backs a claim.",
        "किसी दावे के पीछे के सटीक स्रोत (उद्धरण या गणना की गई संख्या) का हवाला।",
        ("citations", "cite", "cites", "cited"),
    ),
    Term(
        "Prompt injection",
        "Hidden instructions inside a text that try to trick an AI into doing something else.",
        "टेक्स्ट में छिपे निर्देश जो AI को धोखे से कुछ और करवाने की कोशिश करते हैं।",
        ("injection",),
    ),
    Term(
        "Pump and dump",
        "A scam: hype a stock to push its price up, then sell to the people who bought late.",
        "एक धोखा: किसी शेयर का प्रचार कर कीमत बढ़ाना, फिर देर से खरीदने वालों को बेच देना।",
        ("pump-and-dump",),
    ),
    Term(
        "Trust tier",
        "How much Argos trusts a source: filings and regulators most, anonymous social posts least.",
        "Argos किसी स्रोत पर कितना भरोसा करता है: फ़ाइलिंग और नियामक सबसे ज़्यादा, गुमनाम सोशल पोस्ट सबसे कम।",
        ("trust tiers",),
    ),
    Term(
        "Base rate",
        "How often this kind of thing happened in the past, before looking at today's news.",
        "आज की खबरें देखने से पहले, अतीत में ऐसा कितनी बार हुआ।",
    ),
    Term(
        "Edge",
        "How far the chance is from 50%; a bigger edge means a clearer call.",
        "संभावना 50% से कितनी दूर है; बड़ी बढ़त मतलब ज़्यादा साफ़ अनुमान।",
        ("no edge",),
    ),
    Term(
        "Stress test",
        "Checking what a bad scenario, such as a sudden market crash, would do to the portfolio.",
        "बुरी स्थिति, जैसे अचानक बाज़ार गिरने, में पोर्टफ़ोलियो का क्या होगा इसकी जाँच।",
        ("stress tests",),
    ),
    Term(
        "Pre-mortem",
        "Imagining the call has already failed and listing the most likely reasons why.",
        "मान लेना कि अनुमान गलत हो चुका है और उसके सबसे संभावित कारण लिखना।",
        ("premortem",),
    ),
    Term(
        "Invalidation level",
        "A price that, if reached, shows the call was wrong.",
        "ऐसी कीमत जिस पर पहुँचने से पता चलता है कि अनुमान गलत था।",
        ("invalidation", "invalidation levels", "invalidation triggers"),
    ),
    Term(
        "Coin flip",
        "A 50-50 chance: no real edge either way.",
        "50-50 की संभावना: किसी भी तरफ़ कोई असली बढ़त नहीं।",
        ("coin toss",),
    ),
)

_BY_NAME = {spelling.casefold(): t for t in TERMS for spelling in t.spellings}


def lookup(name: str) -> Term | None:
    """The entry for a term or any of its spellings, ignoring case; None if it is not in the glossary."""
    return _BY_NAME.get(name.strip().casefold())


def define(name: str) -> str:
    """The one-line definition of a glossary term (raises KeyError for an unknown term)."""
    term = lookup(name)
    if term is None:
        raise KeyError(name)
    return term.definition


@cache
def _pattern(term: Term) -> re.Pattern[str]:
    """Whole-word, case-insensitive match for any spelling of a term (longest spelling first)."""
    spellings = sorted(term.spellings, key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, spellings)) + r")(?!\w)", re.IGNORECASE)


def find_terms(text: str) -> list[Term]:
    """Glossary terms that appear in a text, in glossary order, each listed once."""
    return [t for t in TERMS if _pattern(t).search(text)]


def search(query: str) -> list[Term]:
    """Entries whose name, spellings, definition or Hindi contain the query; every entry for a blank query."""
    q = query.strip().casefold()
    if not q:
        return list(TERMS)
    return [t for t in TERMS if q in " ".join((*t.spellings, t.definition, t.hindi)).casefold()]
