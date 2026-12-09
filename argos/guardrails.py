"""Output guardrails: education, not advice. Runs on every piece of text shown to users."""

from __future__ import annotations

import re

from . import DISCLAIMER

BANNED = [
    (r"\bguarantee(d|s)?\b", "no guarantees in markets"),
    (
        r"\b(sure[- ]shot|risk[- ]free|can'?t lose|cannot lose|100% (safe|sure|certain))\b",
        "no certainty claims",
    ),
    (
        r"\b(you should|you must|we recommend( that)? you|go ahead and)\s+(buy|sell|invest|exit|book)\b",
        "no personal advice",
    ),
    (r"\b(strong buy|strong sell)\b", "no trade calls"),
    (r"\b(double|triple) your money\b", "no promised returns"),
    (r"\bwill (definitely|surely|certainly) (rise|fall|go up|go down)\b", "no certainty claims"),
]
COMPILED = [(re.compile(p, re.IGNORECASE), why) for p, why in BANNED]
REMOVED = "[removed: not allowed in educational research]"


def lint(text: str) -> list[str]:
    """Reasons for every banned phrase found in text (empty = clean)."""
    return [why for rx, why in COMPILED if rx.search(text)]


def enforce(text: str) -> tuple[str, list[str]]:
    """Neutralise banned phrases and make sure the disclaimer is present."""
    issues = lint(text)
    for rx, _ in COMPILED:
        text = rx.sub(REMOVED, text)
    if DISCLAIMER not in text:
        text = text.rstrip() + "\n\n" + DISCLAIMER
    return text, issues
