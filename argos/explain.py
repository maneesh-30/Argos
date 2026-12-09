"""The Teacher: plain-language explanations for a first-time investor, in English and Hindi."""
from __future__ import annotations

from . import DISCLAIMER
from .data.universe import name_of
from .guardrails import enforce
from .models import Forecast

# Probability band edges for plain-language odds.
FAIRLY_LIKELY, LEAN_LIKELY, LEAN_UNLIKELY, FAIRLY_UNLIKELY = 0.65, 0.55, 0.45, 0.35
SMALL_MOVE_PP = 0.2        # contributions smaller than this are not worth explaining
MAX_REASONS = 3
CALLS_OUT_OF = 10          # "if we made 10 calls like this one"

DISCLAIMER_HI = ("यह केवल शिक्षा के लिए है, निवेश सलाह नहीं। संभावना वादा नहीं होती; बाज़ार गिर सकता है और "
                 "आपका पैसा घट सकता है। Argos केवल काग़ज़ी (नकली) ट्रेड करता है।")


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
        lines.append(f"**What we ignored:** {n_kept_out} item(s) looked like rumours, hype or tricks, so we did not "
                     f"let them change the number. You can see each one and the reason in the Red-Team panel.")
    lines.append("**Before you act on anything:** a 4-week view is short and noisy. Never put money you need soon "
                 "into one stock, and spread risk across many.")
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
        lines.append(f"**हमने क्या नज़रअंदाज़ किया:** {n_kept_out} ख़बरें अफ़वाह, हाइप या धोखा लगीं, इसलिए उन्हें अनुमान में शामिल नहीं किया।")
    lines.append(DISCLAIMER_HI)
    return "\n\n".join(lines)


def speech_text(f: Forecast) -> str:
    """Short version for the browser's text-to-speech button."""
    return (f"Argos estimates a {f.probability:.0%} chance that {name_of(f.ticker)} beats the Nifty 50 over the next "
            f"four weeks. That is a probability, not a promise. {DISCLAIMER}")
