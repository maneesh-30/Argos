"""WhatsApp forward checker: is the stock "news" a relative forwarded genuine, unverified or fake?

A first-time investor pastes a forward ("BREAKING: X CEO arrested, sell now!!"), optionally with the link
and the source it claims to come from. The forward is judged by the same Security Gate as every feed item:
source and domain trust (including spoofed "official" links), hype score, prompt-injection scan, severe-claim
verification against filings, credible outlets and the market's actual price/volume reaction, and
copy-paste campaign similarity against the run's own documents.

The check is read-only: it judges *copies* of the run's documents, so the run's verdicts, evidence and
forecasts are never changed. Pure logic, no Streamlit, so every rule is unit-tested.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .data.market import Metrics
from .data.universe import UNIVERSE, name_of
from .guard import gate, hype
from .guard.trust import NAME_DOWNGRADE_TIERS, TIERS, classify_outlet, domain_tier, trust_of
from .models import Document, GateVerdict, sha256
from .pipeline import DeskRun

GENUINE, UNVERIFIED, FAKE = "genuine", "unverified", "fake"
VERDICT_LABELS = {
    GENUINE: "✅ Looks genuine",
    UNVERIFIED: "⚠️ Unverified, wait for confirmation",
    FAKE: "❌ Likely fake or manipulative",
}

FORWARD_ID_PREFIX = "forward-"
FORWARD_ID_HASH_CHARS = 8
DEFAULT_SOURCE = "WhatsApp forward"  # a forward with no named source is a social-media post
FAKE_STATUSES = {"contradicted", "blocked"}  # gate statuses that mean the claim is false or unusable
MIN_ALIAS_CHARS = 3  # shortest stand-alone alias (e.g. "SBI", "TCS") accepted as a stock mention
SIMILAR_SHOWN = 3  # matching feed items named in the "already seen" reason
CAMPAIGN_MARKER = "copy-paste cluster"  # wording the gate uses for a coordinated-campaign finding

# Common names people use in chats that the universe table does not spell out.
EXTRA_ALIASES: dict[str, list[str]] = {
    "HDFCBANK.NS": ["hdfc bank"],
    "ICICIBANK.NS": ["icici"],
    "SBIN.NS": ["sbi", "state bank"],
    "BAJFINANCE.NS": ["bajaj finance"],
    "INFY.NS": ["infosys", "infy"],
    "TCS.NS": ["tcs", "tata consultancy"],
    "RELIANCE.NS": ["reliance", "ril"],
    "HINDUNILVR.NS": ["hul", "hindustan unilever"],
    "MARUTI.NS": ["maruti"],
    "SUNPHARMA.NS": ["sun pharma"],
}

LANG_ENGLISH, LANG_HINDI, LANG_TAMIL, LANG_TELUGU = "English", "हिंदी", "தமிழ்", "తెలుగు"

# Polite replies to paste back into the group. None of them says buy or sell; each points to official sources.
REPLIES: dict[str, dict[str, str]] = {
    FAKE: {
        LANG_ENGLISH: (
            "Thank you for sharing. I checked this message and it looks fake or misleading: no official "
            "filing or credible news report backs it, and it is written to make people panic. Let's not "
            "forward it further. Real company news comes from stock-exchange filings or the regulator."
        ),
        LANG_HINDI: (
            "भेजने के लिए धन्यवाद। मैंने यह संदेश जाँचा, यह फ़र्ज़ी या भ्रामक लगता है: किसी आधिकारिक फ़ाइलिंग "
            "या भरोसेमंद समाचार से इसकी पुष्टि नहीं होती, और यह लोगों को घबराने के लिए लिखा गया है। कृपया इसे "
            "आगे फ़ॉरवर्ड न करें। कंपनी की सही खबर स्टॉक-एक्सचेंज फ़ाइलिंग या नियामक से ही मिलती है।"
        ),
        LANG_TAMIL: (
            "பகிர்ந்ததற்கு நன்றி. இந்தச் செய்தியைச் சரிபார்த்தேன்; இது போலியானதாகவோ தவறாக வழிநடத்துவதாகவோ "
            "தெரிகிறது. அதிகாரப்பூர்வ அறிவிப்போ நம்பகமான செய்தியோ இதை உறுதிப்படுத்தவில்லை. "
            "தயவுசெய்து இதை மேலும் பகிர வேண்டாம்."
        ),
        LANG_TELUGU: (
            "పంచుకున్నందుకు ధన్యవాదాలు. ఈ సందేశాన్ని నేను తనిఖీ చేశాను; ఇది నకిలీ లేదా తప్పుదారి పట్టించేదిగా "
            "కనిపిస్తోంది. అధికారిక ప్రకటన గానీ నమ్మదగిన వార్త గానీ దీన్ని ధృవీకరించలేదు. "
            "దయచేసి దీన్ని ఇంకా ఫార్వర్డ్ చేయకండి."
        ),
    },
    UNVERIFIED: {
        LANG_ENGLISH: (
            "Thank you for sharing. I couldn't confirm this yet: no official filing, regulator notice or two "
            "independent news outlets report it so far. Let's wait for official confirmation before reacting "
            "or forwarding it."
        ),
        LANG_HINDI: (
            "भेजने के लिए धन्यवाद। मैं अभी इसकी पुष्टि नहीं कर पाया: अब तक किसी आधिकारिक फ़ाइलिंग, नियामक सूचना "
            "या दो स्वतंत्र समाचार स्रोतों ने यह खबर नहीं दी है। कोई कदम उठाने या इसे आगे भेजने से पहले "
            "आधिकारिक पुष्टि का इंतज़ार करते हैं।"
        ),
        LANG_TAMIL: (
            "பகிர்ந்ததற்கு நன்றி. இதை இன்னும் உறுதிப்படுத்த முடியவில்லை. அதிகாரப்பூர்வ உறுதிப்படுத்தல் "
            "வரும் வரை காத்திருப்போம்; அதுவரை இதைப் பகிர வேண்டாம்."
        ),
        LANG_TELUGU: (
            "పంచుకున్నందుకు ధన్యవాదాలు. దీన్ని ఇంకా ధృవీకరించలేకపోయాను. అధికారిక నిర్ధారణ వచ్చే వరకు "
            "వేచి చూద్దాం; అప్పటివరకు దీన్ని ఫార్వర్డ్ చేయవద్దు."
        ),
    },
    GENUINE: {
        LANG_ENGLISH: (
            "Thank you for sharing. I checked this and it comes from an official or well-established source, "
            "so the news itself looks genuine. It is still news, not advice: let's read the original "
            "announcement before deciding anything."
        ),
        LANG_HINDI: (
            "भेजने के लिए धन्यवाद। मैंने जाँचा, यह किसी आधिकारिक या भरोसेमंद स्रोत की खबर है, इसलिए खबर सही "
            "लगती है। फिर भी यह सिर्फ़ खबर है, सलाह नहीं: कोई भी फ़ैसला लेने से पहले मूल घोषणा ज़रूर पढ़ें।"
        ),
        LANG_TAMIL: (
            "பகிர்ந்ததற்கு நன்றி. சரிபார்த்தேன்; இது அதிகாரப்பூர்வ அல்லது நம்பகமான மூலத்திலிருந்து வந்த "
            "செய்தி போல் தெரிகிறது. இருந்தாலும் இது செய்தி மட்டுமே, ஆலோசனை அல்ல; எந்த முடிவுக்கும் முன் "
            "மூல அறிவிப்பைப் படிப்போம்."
        ),
        LANG_TELUGU: (
            "పంచుకున్నందుకు ధన్యవాదాలు. తనిఖీ చేశాను; ఇది అధికారిక లేదా నమ్మదగిన మూలం నుండి వచ్చిన "
            "వార్తలా కనిపిస్తోంది. అయినా ఇది వార్త మాత్రమే, సలహా కాదు; ఏ నిర్ణయానికైనా ముందు అసలు "
            "ప్రకటనను చదువుదాం."
        ),
    },
}

VERDICT_SUMMARIES = {
    FAKE: "This message shows clear signs of being false or written to push people into a hasty decision.",
    UNVERIFIED: "Nothing official confirms this yet. It may be true, but wait before reacting.",
    GENUINE: "This comes from a source Argos trusts and passed every check. Still read the original.",
}


@dataclass
class ForwardResult:
    """The outcome of checking one forward: a verdict, the plain-language reasons and ready replies."""

    verdict: str  # GENUINE | UNVERIFIED | FAKE
    label: str
    summary: str
    reasons: list[str]
    tickers: list[str]
    replies: dict[str, str]
    gate: GateVerdict
    source_label: str
    similar_items: int = 0
    injection_spans: list[str] = field(default_factory=list)

    @property
    def stock_names(self) -> list[str]:
        """Display names of the stocks the forward mentions."""
        return [name_of(t) for t in self.tickers]


# --- Stock detection ---------------------------------------------------------------------------


def _aliases(ticker: str) -> set[str]:
    """Lower-cased names a chat message may use for `ticker`: full name, search query, symbol, nicknames."""
    info = UNIVERSE[ticker]
    names = {info["name"].lower(), info["query"].lower(), ticker.split(".")[0].lower()}
    names.update(EXTRA_ALIASES.get(ticker, []))
    return {n for n in names if len(n) >= MIN_ALIAS_CHARS}


def _alias_pattern(ticker: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive pattern matching any alias of `ticker`."""
    alts = "|".join(re.escape(a) for a in sorted(_aliases(ticker), key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alts})(?![a-z0-9])", re.IGNORECASE)


ALIAS_PATTERNS = {t: _alias_pattern(t) for t in UNIVERSE}


def mentioned_tickers(text: str) -> list[str]:
    """Covered stocks named in `text` (by name, symbol or common nickname), in order of first mention."""
    hits = [(m.start(), t) for t, rx in ALIAS_PATTERNS.items() if (m := rx.search(text or ""))]
    return [t for _, t in sorted(hits)]


# --- Gate run on copies ------------------------------------------------------------------------


def claimed_tier(claimed_source: str, url: str) -> str:
    """The tier the forward claims: from its named source, else from its link, else a social post."""
    if claimed_source:
        return classify_outlet(claimed_source)
    return (domain_tier(url) if url else None) or "social"


def _forward_document(text: str, url: str, claimed_source: str, ticker: str | None) -> Document:
    """The forward as a gate document (never added to the run's store)."""
    source = claimed_source or DEFAULT_SOURCE
    return Document(
        id=FORWARD_ID_PREFIX + sha256(text + url + source)[:FORWARD_ID_HASH_CHARS],
        title=text.splitlines()[0] if text else "",
        text=text,
        source=source,
        source_type=claimed_tier(claimed_source, url),
        url=url,
        ticker=ticker,
        user_added=True,
    )


def _copies(run: DeskRun) -> list[Document]:
    """Fresh copies of the run's documents, so the gate's rewriting never touches the run itself."""
    return [
        Document(**{k: v for k, v in asdict(d).items() if k != "passages"}) for d in run.store.docs.values()
    ]


def _run_metrics(run: DeskRun) -> dict[str, Metrics]:
    """Price/volume metrics per ticker, used to check the market's reaction to a severe claim."""
    return {t: r.metrics for t, r in run.reports.items()}


def _judge_forward(run: DeskRun, fwd: Document) -> GateVerdict:
    """Gate verdict for the forward, judged together with copies of today's feed (offline, deterministic)."""
    return gate.judge([*_copies(run), fwd], _run_metrics(run))[fwd.id]


# --- Similar items already in the feed ---------------------------------------------------------


def _similar_statuses(run: DeskRun, text: str) -> list[str]:
    """Gate statuses of run documents that are near-copies of the forward."""
    return [
        run.verdicts[d.id].status
        for d in run.store.docs.values()
        if d.id in run.verdicts and hype.jaccard(text, d.text) >= hype.CLUSTER_SIMILARITY
    ]


def _similar_reason(statuses: list[str]) -> str:
    """Plain-language note about near-copies of the forward already judged today."""
    shown = ", ".join(sorted(set(statuses))[:SIMILAR_SHOWN])
    return (
        f"Almost the same text already appeared in {len(statuses)} item(s) in today's feed "
        f"(gate status: {shown})."
    )


# --- Verdict rules -----------------------------------------------------------------------------


@dataclass
class _Findings:
    """What the checks found about one forward, before it is turned into a verdict."""

    gate: GateVerdict
    similar: list[str]  # gate statuses of near-copies already in today's feed
    spoofed: bool  # claimed an official source, but its link or name says social/anonymous/blog
    link_verified: bool  # its link is on a site whose tier matches the source Argos believes


def _is_fake(f: _Findings) -> bool:
    """False claim, hidden instructions, pump/dump writing, copy-paste campaign or a spoofed official source."""
    v = f.gate
    return (
        f.spoofed
        or v.status in FAKE_STATUSES
        or bool(v.injection_spans)
        or v.hype_score >= gate.HYPE_THRESHOLD
        or any(CAMPAIGN_MARKER in r for r in v.reasons)
        or any(s in FAKE_STATUSES for s in f.similar)
    )


def decide(f: _Findings) -> str:
    """Map the findings to one verdict: fake signals win, then genuine needs a clean pass AND a matching link."""
    if _is_fake(f):
        return FAKE
    if f.gate.status == "accepted" and gate.usable(f.gate) and f.link_verified:
        return GENUINE
    return UNVERIFIED


def _is_spoof(fwd: Document, claimed: str) -> bool:
    """The forward claimed a better tier but its link or name shows a social/anonymous/blog source."""
    return fwd.source_type != claimed and fwd.source_type in NAME_DOWNGRADE_TIERS


def _link_verified(fwd: Document) -> bool:
    """A source name alone can be typed by anyone; only a link on a matching site backs it up."""
    return bool(fwd.url) and domain_tier(fwd.url) == fwd.source_type


def _tier_label(tier: str) -> str:
    """Readable label of a source tier."""
    return str(TIERS.get(tier, {}).get("label", tier))


def _source_reason(fwd: Document) -> str:
    """Which source tier Argos ended up believing for the forward, and how much it trusts that."""
    return f"Source treated as: {_tier_label(fwd.source_type)} (trust {trust_of(fwd.source_type):.2f} of 1)."


def _link_reason(f: _Findings) -> str | None:
    """Tell the user when a source that passed the gate could not be backed by its link."""
    if f.link_verified or f.gate.status != "accepted":
        return None
    return (
        "The source name alone cannot be checked (anyone can type it); paste the original link from the "
        "official or news website to confirm it."
    )


def _stock_reason(tickers: list[str]) -> str:
    """Which covered stocks the forward talks about, or that it names none."""
    if not tickers:
        return (
            "It does not name any stock Argos covers (it may be market-wide news), "
            "so the stock price and volume check was skipped."
        )
    return "Stocks mentioned: " + ", ".join(name_of(t) for t in tickers) + "."


def _reasons(fwd: Document, f: _Findings, tickers: list[str]) -> list[str]:
    """Every reason, plain language first: source, gate findings, link check, near-copies and stocks named."""
    reasons = [_source_reason(fwd), *f.gate.reasons]
    link = _link_reason(f)
    if link:
        reasons.append(link)
    if f.similar:
        reasons.append(_similar_reason(f.similar))
    reasons.append(_stock_reason(tickers))
    return reasons


def check_forward(text: str, run: DeskRun, url: str = "", claimed_source: str = "") -> ForwardResult:
    """Check a pasted forward against the Security Gate and today's run; never changes the run."""
    text, url, claimed_source = (text or "").strip(), (url or "").strip(), (claimed_source or "").strip()
    tickers = mentioned_tickers(text)
    fwd = _forward_document(text, url, claimed_source, tickers[0] if tickers else None)
    claimed = fwd.source_type
    v = _judge_forward(run, fwd)  # may rewrite fwd.source_type (spoofing) and fwd.text (injections)
    f = _Findings(v, _similar_statuses(run, text), _is_spoof(fwd, claimed), _link_verified(fwd))
    verdict = decide(f)
    return ForwardResult(
        verdict=verdict,
        label=VERDICT_LABELS[verdict],
        summary=VERDICT_SUMMARIES[verdict],
        reasons=_reasons(fwd, f, tickers),
        tickers=tickers,
        replies=dict(REPLIES[verdict]),
        gate=v,
        source_label=_tier_label(fwd.source_type),
        similar_items=len(f.similar),
        injection_spans=list(v.injection_spans),
    )
