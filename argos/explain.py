"""The Teacher: plain-language explanations for a first-time investor, in English, Hindi, Tamil and Telugu.

Also the small pure helpers the Verdict and Debate tabs use to make a forecast easier to grasp: the
"about N in 10" icon array, what would change the view, and how strongly the Bull and Bear disagree.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import DISCLAIMER
from .data.universe import name_of
from .guardrails import enforce
from .models import Argument, Contribution, Forecast
from .scoring import NO_EDGE_BELOW, P_MAX, P_MIN

# Probability band edges for plain-language odds.
FAIRLY_LIKELY, LEAN_LIKELY, LEAN_UNLIKELY, FAIRLY_UNLIKELY = 0.65, 0.55, 0.45, 0.35
SMALL_MOVE_PP = 0.2  # contributions smaller than this are not worth explaining
MAX_REASONS = 3
CALLS_OUT_OF = 10  # "if we made 10 calls like this one"

DISCLAIMER_HI = (
    "यह केवल शिक्षा के लिए है, निवेश सलाह नहीं। संभावना वादा नहीं होती; बाज़ार गिर सकता है और "
    "आपका पैसा घट सकता है। Argos केवल काग़ज़ी (नकली) ट्रेड करता है।"
)


def _odds_words(p: float) -> str:
    """Everyday words for a probability, so a first-time investor is not handed a bare number."""
    if p >= FAIRLY_LIKELY:
        return "fairly likely"
    if p >= LEAN_LIKELY:
        return "slightly more likely than not"
    if p > LEAN_UNLIKELY:
        return "about as likely as a coin toss"
    if p > FAIRLY_UNLIKELY:
        return "slightly less likely than not"
    return "fairly unlikely"


def _hits_out_of_ten(p: float) -> tuple[int, int]:
    """How many of 10 similar calls we would expect to come true, and not."""
    hits = round(p * CALLS_OUT_OF)
    return hits, CALLS_OUT_OF - hits


def riya_mode(f: Forecast, n_kept_out: int) -> str:
    """English explanation for a first-time investor ("Riya"), with guardrails applied."""
    name = name_of(f.ticker)
    ups = [c for c in f.contributions if c.delta > SMALL_MOVE_PP]
    downs = [c for c in f.contributions if c.delta < -SMALL_MOVE_PP]
    hits, misses = _hits_out_of_ten(f.probability)
    lines = [
        f"**In one line:** We think it is {_odds_words(f.probability)} that {name} does better than the overall "
        f"market (the Nifty 50) over the next 4 weeks. Our number is **{f.probability:.0%}**.",
        f"**What {f.probability:.0%} means:** if we made 10 calls like this one, we would expect about "
        f"{hits} to come true and {misses} not to. It is a chance, not a promise.",
    ]
    if ups:
        lines.append("**Pushing it up:** " + "; ".join(c.label.lower() for c in ups[:MAX_REASONS]) + ".")
    if downs:
        lines.append("**Pulling it down:** " + "; ".join(c.label.lower() for c in downs[:MAX_REASONS]) + ".")
    if n_kept_out:
        lines.append(
            f"**What we ignored:** {n_kept_out} item(s) looked like rumours, hype or tricks, so we did not "
            f"let them change the number. You can see each one and the reason in the Red-Team panel."
        )
    lines.append(
        "**Before you act on anything:** a 4-week view is short and noisy. Never put money you need soon "
        "into one stock, and spread risk across many."
    )
    text, _ = enforce("\n\n".join(lines))
    return text


def hindi_mode(f: Forecast, n_kept_out: int) -> str:
    """The same explanation in Hindi, for readers more at home in it."""
    name = name_of(f.ticker)
    p = f.probability
    hits, misses = _hits_out_of_ten(p)
    if p >= LEAN_LIKELY:
        view = "थोड़ी ज़्यादा संभावना है"
    elif p > LEAN_UNLIKELY:
        view = "सिक्का उछालने जैसी बराबर संभावना है"
    else:
        view = "थोड़ी कम संभावना है"
    lines = [
        f"**एक लाइन में:** हमारे हिसाब से अगले 4 हफ़्तों में {name} के पूरे बाज़ार (निफ्टी 50) से बेहतर करने की {view}। "
        f"हमारा अनुमान **{p:.0%}** है।",
        f"**{p:.0%} का मतलब:** अगर हम ऐसे 10 अनुमान लगाएँ, तो लगभग {hits} सही और "
        f"{misses} ग़लत हो सकते हैं। यह संभावना है, गारंटी नहीं।",
    ]
    if n_kept_out:
        lines.append(
            f"**हमने क्या नज़रअंदाज़ किया:** {n_kept_out} ख़बरें अफ़वाह, हाइप या धोखा लगीं, इसलिए उन्हें अनुमान में शामिल नहीं किया।"
        )
    lines.append(DISCLAIMER_HI)
    return "\n\n".join(lines)


def speech_text(f: Forecast) -> str:
    """Short version for the browser's text-to-speech button."""
    return (
        f"Argos estimates a {f.probability:.0%} chance that {name_of(f.ticker)} beats the Nifty 50 over the next "
        f"four weeks. That is a probability, not a promise. {DISCLAIMER}"
    )


# --- Tamil and Telugu ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class LanguagePack:
    """Every sentence of the regional-language explanation, as templates with named fields.

    Templates take ``name`` (company), ``view`` (odds in words), ``p`` (probability), ``hits``/``misses``
    (out of 10) and ``n`` (items kept out). Numbers stay as digits so they read the same in every script.
    """

    one_line: str
    meaning: str
    view_likely: str
    view_even: str
    view_unlikely: str
    kept_out: str
    disclaimer: str


DISCLAIMER_TA = (
    "இது கல்விக்காக மட்டுமே, முதலீட்டு ஆலோசனை அல்ல. வாய்ப்பு என்பது வாக்குறுதி அல்ல; சந்தை சரியலாம், "
    "உங்கள் பணம் குறையலாம். Argos காகித (போலி) வர்த்தகங்களை மட்டுமே செய்கிறது. முதலீடு செய்வதற்கு முன் "
    "SEBI-இல் பதிவு பெற்ற ஆலோசகரிடம் பேசுங்கள்."
)

DISCLAIMER_TE = (
    "ఇది కేవలం విద్య కోసం, పెట్టుబడి సలహా కాదు. అవకాశం అంటే వాగ్దానం కాదు; మార్కెట్ పడిపోవచ్చు, "
    "మీ డబ్బు తగ్గవచ్చు. Argos కేవలం కాగితపు (నకిలీ) ట్రేడ్‌లు మాత్రమే చేస్తుంది. పెట్టుబడి పెట్టే ముందు "
    "SEBI-లో నమోదైన సలహాదారుని సంప్రదించండి."
)

TAMIL = LanguagePack(
    one_line=(
        "**ஒரு வரியில்:** எங்கள் கணக்குப்படி, அடுத்த 4 வாரங்களில் {name} ஒட்டுமொத்த சந்தையை (நிஃப்டி 50) "
        "விட சிறப்பாகச் செயல்பட {view}. எங்கள் மதிப்பீடு **{p:.0%}**."
    ),
    meaning=(
        "**{p:.0%} என்பதன் பொருள்:** இதுபோன்ற 10 கணிப்புகளைச் செய்தால், சுமார் {hits} சரியாகவும் "
        "{misses} தவறாகவும் இருக்கலாம். இது ஒரு வாய்ப்பு மட்டுமே, உத்தரவாதம் அல்ல."
    ),
    view_likely="சற்று அதிக வாய்ப்பு உள்ளது",
    view_even="நாணயத்தைச் சுண்டுவது போல சம வாய்ப்பு உள்ளது",
    view_unlikely="சற்று குறைவான வாய்ப்பு உள்ளது",
    kept_out=(
        "**நாங்கள் புறக்கணித்தவை:** {n} செய்திகள் வதந்தி, மிகைப்படுத்தல் அல்லது ஏமாற்று போலத் தோன்றின, "
        "எனவே அவற்றை மதிப்பீட்டில் சேர்க்கவில்லை."
    ),
    disclaimer=DISCLAIMER_TA,
)

TELUGU = LanguagePack(
    one_line=(
        "**ఒక్క మాటలో:** మా లెక్క ప్రకారం, రాబోయే 4 వారాల్లో {name} మొత్తం మార్కెట్ (నిఫ్టీ 50) కంటే "
        "మెరుగ్గా రాణించే {view}. మా అంచనా **{p:.0%}**."
    ),
    meaning=(
        "**{p:.0%} అంటే:** ఇలాంటి 10 అంచనాలు వేస్తే, సుమారు {hits} నిజమవుతాయి, {misses} కాకపోవచ్చు. "
        "ఇది ఒక అవకాశం మాత్రమే, హామీ కాదు."
    ),
    view_likely="అవకాశం కొంచెం ఎక్కువగా ఉంది",
    view_even="అవకాశం నాణెం ఎగరేసినట్లు సమానంగా ఉంది",
    view_unlikely="అవకాశం కొంచెం తక్కువగా ఉంది",
    kept_out=("**మేము పట్టించుకోనివి:** {n} వార్తలు పుకార్లు, అతిశయోక్తి లేదా మోసంలా అనిపించాయి, అందుకే వాటిని అంచనాలో చేర్చలేదు."),
    disclaimer=DISCLAIMER_TE,
)


def _pack_view(pack: LanguagePack, p: float) -> str:
    """The odds in words, using the same bands as the Hindi explanation."""
    if p >= LEAN_LIKELY:
        return pack.view_likely
    if p > LEAN_UNLIKELY:
        return pack.view_even
    return pack.view_unlikely


def regional_mode(pack: LanguagePack, f: Forecast, n_kept_out: int) -> str:
    """The beginner explanation in the language of ``pack``; same structure and numbers as ``hindi_mode``."""
    p = f.probability
    hits, misses = _hits_out_of_ten(p)
    fields = {"name": name_of(f.ticker), "view": _pack_view(pack, p), "p": p, "hits": hits, "misses": misses}
    lines = [pack.one_line.format(**fields), pack.meaning.format(**fields)]
    if n_kept_out:
        lines.append(pack.kept_out.format(n=n_kept_out))
    lines.append(pack.disclaimer)
    return "\n\n".join(lines)


def tamil_mode(f: Forecast, n_kept_out: int) -> str:
    """The beginner explanation in Tamil."""
    return regional_mode(TAMIL, f, n_kept_out)


def telugu_mode(f: Forecast, n_kept_out: int) -> str:
    """The beginner explanation in Telugu."""
    return regional_mode(TELUGU, f, n_kept_out)


def spoken(text: str) -> str:
    """Markdown explanation turned into plain text for the browser's voice (no asterisks read aloud)."""
    return text.replace("**", "")


# --- "About N in 10" icon array -----------------------------------------------------------------------

FILLED_DOT, HOLLOW_DOT = "●", "○"


def icon_array(p: float) -> str:
    """Ten dots: one filled dot for each of 10 similar calls we would expect to come true."""
    hits, misses = _hits_out_of_ten(p)
    return FILLED_DOT * hits + HOLLOW_DOT * misses


def icon_array_text(p: float) -> str:
    """The icon array in words, so it never relies on shape or colour alone."""
    hits, misses = _hits_out_of_ten(p)
    return (
        f"About {hits} in {CALLS_OUT_OF}: {hits} filled dots for calls like this that would come true, "
        f"{misses} hollow dots for calls that would not."
    )


# --- What would change this view ----------------------------------------------------------------------

ADJUSTMENT_PREFIXES = ("Humility adjustment", "Hard cap")  # bookkeeping steps, not evidence
RATE_LABEL = "Interest-rate"
MAX_CHANGE_FACTORS = 2
PP_PER_UNIT = 100  # contributions are in percentage points
COIN_FLIP = 0.5


def _bounded(p: float) -> float:
    """A probability kept inside the engine's 20-80% cap."""
    return max(P_MIN, min(P_MAX, p))


def _evidence_steps(f: Forecast) -> list[Contribution]:
    """Contributions that come from evidence, largest effect first."""
    steps = [c for c in f.contributions if not c.label.startswith(ADJUSTMENT_PREFIXES)]
    return sorted(steps, key=lambda c: abs(c.delta), reverse=True)


def _flip_line(c: Contribution, p: float) -> str:
    """What removing or reversing one contribution would roughly do to the probability."""
    without = _bounded(p - c.delta / PP_PER_UNIT)
    flipped = _bounded(p - 2 * c.delta / PP_PER_UNIT)
    return (
        f"**{c.label}** ({c.delta:+.1f} pp): without it the chance would be about {without:.0%}; "
        f"if it turned the other way, about {flipped:.0%}."
    )


def _rate_line(f: Forecast) -> str:
    """How an RBI rate decision would move the view."""
    rate = next((c for c in f.contributions if c.label.startswith(RATE_LABEL)), None)
    if rate is None:
        return (
            "**Rates:** a surprise RBI repo-rate move (say 25-50 basis points) would add a rate effect that "
            "is not in today's evidence; banks and real estate react most."
        )
    flipped = _bounded(f.probability - 2 * rate.delta / PP_PER_UNIT)
    return (
        f"**Rates:** an RBI decision the opposite way would reverse the {rate.delta:+.1f} pp rate effect, "
        f"taking the chance to about {flipped:.0%}."
    )


def _edge_line(p: float) -> str:
    """How far the probability is from becoming a 'no edge' (coin flip) call."""
    gap_pp = (abs(p - COIN_FLIP) - NO_EDGE_BELOW) * PP_PER_UNIT
    if gap_pp <= 0:
        return (
            "**The call itself:** this is already a 'no edge' call; it needs a move of more than "
            f"{NO_EDGE_BELOW * PP_PER_UNIT:.0f} pp either way to become a real call."
        )
    way = "fall" if p > COIN_FLIP else "rise"
    return (
        f"**The call itself:** a {way} of about {gap_pp:.0f} pp in the chance would make it a 'no edge' call."
    )


def what_would_change(f: Forecast) -> list[str]:
    """Concrete things that would move this forecast, from data already in it (no model calls).

    The judge's invalidation levels first, then the biggest cited factors and what flipping them would do
    (rough: the humility shrink is not re-applied), then interest rates and the distance to 'no edge'.
    """
    lines = [f"**Watch:** {level}" for level in f.invalidation]
    lines += [_flip_line(c, f.probability) for c in _evidence_steps(f)[:MAX_CHANGE_FACTORS]]
    lines += [_rate_line(f), _edge_line(f.probability)]
    return lines


# --- Dissent score -------------------------------------------------------------------------------------

BULL, BEAR = "Bull", "Bear"
MAX_CITES_COUNTED = 3  # a point backed by many citations counts as at most this strong
DISSENT_MAX = 100
AGREE_BELOW, MIXED_BELOW = 34, 67
LABEL_AGREE, LABEL_MIXED, LABEL_SPLIT = "agree", "mixed", "strongly split"
LABEL_NO_POINTS = "no verified points"


@dataclass(frozen=True)
class Dissent:
    """How strongly the Bull and Bear disagree: 0 = one side has all the evidence, 100 = evenly split."""

    score: int
    label: str
    bull: float
    bear: float


def _side(agent: str) -> str:
    """'Bull', 'Bear', ... from an agent name such as 'Bull (rebuttal)'."""
    return agent.split()[0] if agent else ""


def _side_weight(arguments: list[Argument], side: str) -> float:
    """Verified points for one side, each weighted by how many citations back it (capped)."""
    return float(
        sum(
            max(1, min(len(pt.get("cites", [])), MAX_CITES_COUNTED))
            for a in arguments
            if _side(a.agent) == side
            for pt in a.points
        )
    )


def dissent_label(score: int) -> str:
    """Words for a dissent score."""
    if score < AGREE_BELOW:
        return LABEL_AGREE
    if score < MIXED_BELOW:
        return LABEL_MIXED
    return LABEL_SPLIT


def dissent_score(arguments: list[Argument]) -> Dissent:
    """Balance of the Bull's and Bear's fact-checked cases (opening and rebuttal), on a 0-100 scale."""
    bull, bear = _side_weight(arguments, BULL), _side_weight(arguments, BEAR)
    total = bull + bear
    if total == 0:
        return Dissent(0, LABEL_NO_POINTS, bull, bear)
    score = round(DISSENT_MAX * 2 * min(bull, bear) / total)
    return Dissent(score, dissent_label(score), bull, bear)
