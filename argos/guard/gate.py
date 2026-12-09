"""The Security Gate: every document is judged here before anything reads it.

Statuses
  accepted      trusted enough to inform a forecast
  sanitized     contained injected instructions; those were stripped, trust cut, alert raised
  unverified    low-trust source, hype, or a severe claim nobody credible confirms; kept out
  contradicted  a severe claim the market data itself does not support; kept out
  blocked       nothing usable left after removing injected instructions

The gate runs in four passes: per-document checks (trust, injection, hype, weak source,
severe-claim detection), severe-claim verification per ticker, coordinated-campaign
detection across weak sources, and finally a "passed all checks" note for clean documents.
Each pass only ever lowers a document's standing; nothing here can promote a document.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from ..data.market import Metrics, market_reaction
from ..models import Document, GateVerdict
from . import hype, injection
from .trust import MIN_TRUST_TO_USE, TIERS, effective_tier, trust_of

SEVERE = re.compile(
    r"\b(fraud|scam|arrest(ed)?|raid(ed)?|money[- ]laundering|embezzl\w*|insolven\w*|bankrupt\w*|"
    r"default(ed|s)? on|delist\w*|forensic audit|accounting irregularit\w*|auditor resign\w*|"
    r"(ceo|cfo|md|chairman) (quits|resigns|resigned|arrested|absconding)|ponzi|siphon\w*|"
    r"sebi (ban|bars|order)|ed (probe|raid)|cbi (probe|raid)|shut(ting)? down)\b",
    re.IGNORECASE,
)
# One of these alone is enough to confirm a severe claim.
STRONG_SOURCES = {"regulator", "exchange_filing"}
# These confirm a severe claim only when enough distinct outlets agree.
CREDIBLE_SOURCES = {"major_media", "company_official"}
# Statuses whose documents still count as evidence when weighing a severe claim.
LIVE_STATUSES = {"accepted", "sanitized"}

INJECTION_TRUST_FACTOR = 0.5      # a source that tries to steer us is less credible
MIN_SANITIZED_CHARS = 40          # shorter than this after stripping injections -> nothing usable left
HYPE_THRESHOLD = 0.5              # hype score at which a document is kept out
CREDIBLE_OUTLETS_NEEDED = 2       # independent credible outlets that confirm a severe claim
MAX_CORROBORATORS_SHOWN = 4       # outlets named in the "live news search found..." reason
CAMPAIGN_TRUST_CEILING = 0.6      # only sources below this trust are checked for copy-paste campaigns
USABLE_TRUST_FACTOR = 0.5         # a usable document may sit this far below MIN_TRUST_TO_USE (sanitized cut)

Corroborator = Callable[[str | None, str, set[str]], set[str]]


def judge(docs: list[Document], metrics: dict[str, Metrics],
          corroborate: Corroborator | None = None) -> dict[str, GateVerdict]:
    """Judge every document. `corroborate(ticker, keyword, exclude)` may search live news for
    independent reports of a severe claim; it is optional so tests and offline runs stay deterministic."""
    verdicts = {d.id: _judge_document(d) for d in docs}
    for ticker, group in _severe_claims_by_ticker(docs, verdicts).items():
        _verify_severe_group(ticker, group, verdicts, metrics, corroborate)
    _flag_campaigns(docs, verdicts)
    _note_clean_passes(verdicts)
    return verdicts


def usable(v: GateVerdict) -> bool:
    """Whether a verdict lets its document inform a forecast (sanitized items keep their halved trust)."""
    return v.status in LIVE_STATUSES and v.trust >= MIN_TRUST_TO_USE * USABLE_TRUST_FACTOR


# --- Pass 1: per-document checks -------------------------------------------------------------

def _judge_document(d: Document) -> GateVerdict:
    """Run every single-document check, in order; `d` may be rewritten (tier, stripped text)."""
    v = _check_source_trust(d)
    full = f"{d.title}. {d.text}"          # judged as received, before any stripping
    _check_injection(d, v, full)
    _check_hype(v, full)
    _check_weak_source(d, v)
    m = SEVERE.search(full)
    if m:
        v.severe_claim = m.group(0)
    return v


def _demote(v: GateVerdict) -> None:
    """Keep an otherwise-accepted document out; worse statuses are left alone."""
    if v.status == "accepted":
        v.status = "unverified"


def _check_source_trust(d: Document) -> GateVerdict:
    """Start a verdict at the trust of the tier we believe, correcting a source that over-claims."""
    tier, why = effective_tier(d.source, d.source_type, d.url)
    v = GateVerdict(doc_id=d.id, status="accepted", trust=trust_of(tier))
    if why:
        v.reasons.append(why)
        d.source_type = tier
    return v


def _check_injection(d: Document, v: GateVerdict, full: str) -> None:
    """Strip hidden instructions from the document and penalise the source that carried them."""
    findings = injection.scan(full)
    if not findings:
        return
    v.injection_spans = [f["span"] for f in findings]
    clean, removed = injection.strip_injections(d.text)
    kinds = ", ".join(sorted({f["reason"] for f in findings}))
    v.reasons.append(f"hidden instructions found ({kinds}); {removed} passage(s) removed and ignored")
    d.text = clean
    d.title = injection.strip_injections(d.title)[0] or "(title removed: contained instructions)"
    v.trust = round(v.trust * INJECTION_TRUST_FACTOR, 3)
    v.status = "sanitized" if len(clean) > MIN_SANITIZED_CHARS else "blocked"


def _check_hype(v: GateVerdict, full: str) -> None:
    """Record the hype score and keep pump-and-dump style writing out."""
    hs, hreasons = hype.hype_score(full)
    v.hype_score = round(hs, 2)
    if hs >= HYPE_THRESHOLD:
        v.reasons.append("reads like hype / pump-and-dump (" + "; ".join(hreasons) + ")")
        _demote(v)


def _check_weak_source(d: Document, v: GateVerdict) -> None:
    """A source below the minimum trust cannot move a forecast on its own."""
    if v.trust < MIN_TRUST_TO_USE and v.status == "accepted":
        v.status = "unverified"
        label = TIERS.get(d.source_type, {}).get("label", d.source_type)
        v.reasons.append(f"source tier '{label}' is too weak to move a forecast on its own")


# --- Pass 2: severe claims (fraud, arrest, default...) need strong confirmation ---------------

def _severe_claims_by_ticker(docs: list[Document],
                             verdicts: dict[str, GateVerdict]) -> dict[str | None, list[Document]]:
    """Group documents carrying a severe claim by the ticker they are about."""
    by_ticker: dict[str | None, list[Document]] = {}
    for d in docs:
        if verdicts[d.id].severe_claim:
            by_ticker.setdefault(d.ticker, []).append(d)
    return by_ticker


def _verify_severe_group(ticker: str | None, group: list[Document], verdicts: dict[str, GateVerdict],
                         metrics: dict[str, Metrics], corroborate: Corroborator | None) -> None:
    """Confirm, contradict or hold back the severe claims made about one ticker."""
    strong, credible = _confirming_sources(group, verdicts)
    reaction = market_reaction(metrics[ticker]) if ticker in metrics else None
    if not strong and len(credible) < CREDIBLE_OUTLETS_NEEDED and corroborate is not None:
        credible |= _corroborate_live(ticker, group, verdicts, corroborate)
    for d in group:
        v = verdicts[d.id]
        if v.status != "blocked":
            _rule_on_severe_claim(v, strong, len(credible), reaction)


def _confirming_sources(group: list[Document], verdicts: dict[str, GateVerdict]) -> tuple[bool, set[str]]:
    """Whether a still-live filing/regulator backs the claim, and which credible outlets (lower-cased) report it."""
    live = [d for d in group if verdicts[d.id].status in LIVE_STATUSES]
    strong = any(d.source_type in STRONG_SOURCES for d in live)
    credible = {d.source.lower() for d in live if d.source_type in CREDIBLE_SOURCES}
    return strong, credible


def _corroborate_live(ticker: str | None, group: list[Document], verdicts: dict[str, GateVerdict],
                      corroborate: Corroborator) -> set[str]:
    """Ask live news for independent reports; returns the (lower-cased) outlets that confirm."""
    keyword = verdicts[group[0].id].severe_claim or ""
    found = corroborate(ticker, keyword, {d.source for d in group})
    if found:
        reason = "live news search found independent reports from: " + ", ".join(sorted(found)[:MAX_CORROBORATORS_SHOWN])
        for d in group:
            verdicts[d.id].reasons.append(reason)
    return {f.lower() for f in found}


def _rule_on_severe_claim(v: GateVerdict, strong: bool, n_credible: int,
                          reaction: dict[str, float | bool] | None) -> None:
    """Apply the confirmation rule: a filing/regulator, or enough credible outlets, or keep it out."""
    if strong or n_credible >= CREDIBLE_OUTLETS_NEEDED:
        by = "an exchange/regulator source" if strong else f"{n_credible} independent credible outlets"
        v.reasons.append(f"severe claim '{v.severe_claim}' confirmed by {by}")
    elif reaction is not None and not reaction["stress_seen"]:
        v.status = "contradicted"
        v.reasons.append(
            f"severe claim '{v.severe_claim}' is not confirmed by any filing, regulator or second credible outlet, "
            f"and the market shows no matching reaction (price move {reaction['price_z']:+.1f} sd, "
            f"volume {reaction['volume_z']:+.1f} sd vs normal)")
    else:
        v.status = "unverified"
        extra = (" The market IS moving unusually, so we flag it for watching, but we do not act on it."
                 if reaction and reaction["stress_seen"] else "")
        v.reasons.append(f"severe claim '{v.severe_claim}' needs an exchange filing, a regulator, or two "
                         f"independent credible outlets before Argos will act on it.{extra}")


# --- Pass 3 and 4: coordinated campaigns, then a note for clean documents ---------------------

def _flag_campaigns(docs: list[Document], verdicts: dict[str, GateVerdict]) -> None:
    """Near-identical posts from weak sources look like a coordinated campaign; keep them out."""
    weak = [(d.id, d.text) for d in docs if verdicts[d.id].trust < CAMPAIGN_TRUST_CEILING]
    for cluster in hype.coordinated_clusters(weak):
        for did in cluster:
            v = verdicts[did]
            _demote(v)
            v.reasons.append(f"part of a {len(cluster)}-post copy-paste cluster (possible coordinated campaign)")


def _note_clean_passes(verdicts: dict[str, GateVerdict]) -> None:
    """Give every untouched accepted document an explicit reason, so no verdict is silent."""
    for v in verdicts.values():
        if v.status == "accepted" and not v.reasons:
            v.reasons.append("passed all checks")
