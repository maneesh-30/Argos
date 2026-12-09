"""Display helpers shared by several tabs, so a change is always shown in symbols and words, never colour alone."""

from __future__ import annotations

UP_SYMBOL, DOWN_SYMBOL, FLAT_SYMBOL = "▲", "▼", "■"
UP_WORD, DOWN_WORD, FLAT_WORD = "up", "down", "no change"

# Weights are floats: 0.25 may come back as 0.2500000001, which must still count as "within".
LIMIT_TOLERANCE = 1e-9
WITHIN_LIMIT, OVER_LIMIT = "✅ within limit", "❌ over limit"

# Status is always spelled out in words; the emoji is decoration, never the only signal.
STATUS_BADGE = {
    "accepted": "🟢 accepted",
    "sanitized": "🛡️ sanitized",
    "unverified": "🟡 unverified",
    "contradicted": "🔴 contradicted",
    "blocked": "⛔ blocked",
}
# Most severe first, so the gate table leads with what was kept out.
STATUS_ORDER = {"⛔ blocked": 0, "🔴 contradicted": 1, "🛡️ sanitized": 2, "🟡 unverified": 3, "🟢 accepted": 4}

# Okabe-Ito colour-blind-safe palette (distinguishable with protanopia, deuteranopia and tritanopia),
# chosen to stay readable on Streamlit's dark background.
CB_UP, CB_DOWN, CB_TOTAL = "#56B4E9", "#E69F00", "#CCCCCC"


def arrow(delta: float) -> str:
    """Direction symbol alone, for tight spaces such as bar labels."""
    if delta > 0:
        return UP_SYMBOL
    if delta < 0:
        return DOWN_SYMBOL
    return FLAT_SYMBOL


def up_down(delta: float) -> str:
    """Direction in symbols and words, so a change never depends on colour alone."""
    if delta > 0:
        return f"{UP_SYMBOL} {UP_WORD}"
    if delta < 0:
        return f"{DOWN_SYMBOL} {DOWN_WORD}"
    return f"{FLAT_SYMBOL} {FLAT_WORD}"


def pp_change(delta: float) -> str:
    """A probability change in percentage points, signed so the reader sees the direction in text."""
    return f"{delta * 100:+.1f} pp"


def limit_mark(value: float, limit: float, higher_is_ok: bool = False) -> str:
    """Spell out whether a portfolio figure respects its limit, tolerating float noise at the boundary."""
    ok = value >= limit - LIMIT_TOLERANCE if higher_is_ok else value <= limit + LIMIT_TOLERANCE
    return WITHIN_LIMIT if ok else OVER_LIMIT
