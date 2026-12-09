"""Output encoding and input validation for the Streamlit UI.

Everything Argos shows comes from somewhere it does not control: news headlines, items a user pastes into
the Market Shock panel, source names, URLs and language-model output. ``st.markdown`` interprets Markdown
(links, images, headings, Streamlit colour directives, LaTeX), so any of that text could otherwise inject a
phishing link, fake a heading or restyle the page. This module is the single place that decides how such
text is made safe to render, and how user input is checked before it reaches the pipeline.

Pure functions only (no Streamlit import), so every rule is unit-tested in ``tests/test_ui_safety.py``.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

MAX_TEXT_CHARS = 2000      # Market Shock feed item body
MAX_SOURCE_CHARS = 100     # source name
MAX_URL_CHARS = 300        # optional link
MAX_FEED_ITEMS = 20        # user-added items kept per session
RERUN_COOLDOWN_S = 5.0     # protects the shared LLM quota from button-mashing

# Every ASCII punctuation character CommonMark allows to be backslash-escaped. Escaping all of them is
# simpler and safer than guessing which ones matter in which context (``[`` starts links, ``:`` starts
# Streamlit's ``:red[...]`` directives and autolinks, ``$`` starts LaTeX, ``<`` starts raw HTML ...).
_MD_SPECIAL = set("\\`*_{}[]()#+-.!|<>~$:&\"'=^%@/;?,")

# Bidirectional overrides can make text display differently from what is stored ("Trojan Source").
_BIDI_CONTROLS = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069"}
_ALLOWED_WHITESPACE = {"\n", "\r", "\t"}


def has_control_chars(text: str, allow_newlines: bool = True) -> bool:
    """True if ``text`` contains C0/C1 control characters or bidi overrides (newline/tab optionally allowed)."""
    for ch in text:
        if ch in _BIDI_CONTROLS:
            return True
        if unicodedata.category(ch) == "Cc" and not (allow_newlines and ch in _ALLOWED_WHITESPACE):
            return True
    return False


def strip_control_chars(text: str) -> str:
    """Remove control characters and bidi overrides, keeping newlines and tabs."""
    return "".join(ch for ch in text if ch in _ALLOWED_WHITESPACE
                   or (unicodedata.category(ch) != "Cc" and ch not in _BIDI_CONTROLS))


def escape_md(text: object, max_len: int | None = None, single_line: bool = True) -> str:
    """Render untrusted text as literal text inside ``st.markdown``/``st.caption``.

    Escapes every Markdown/HTML metacharacter, removes control characters and (by default) collapses
    newlines so the text cannot start a heading, list, table or code block of its own.
    """
    s = strip_control_chars("" if text is None else str(text))
    if single_line:
        s = " ".join(s.split())
    if max_len is not None and len(s) > max_len:
        s = s[: max(0, max_len - 1)].rstrip() + "…"
    out = "".join("\\" + ch if ch in _MD_SPECIAL else ch for ch in s)
    # Lines are joined with two spaces + newline (a Markdown line break) so multi-line text stays literal.
    return out if single_line else "  \n".join(out.splitlines())


_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_REF_LINK_DEF = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*\S+.*$", re.MULTILINE)
_DIRECTIVE = re.compile(r":([a-z][a-z0-9_-]*(?:/[a-z0-9_]+)?)\[", re.IGNORECASE)
_HEADING = re.compile(r"^(\s{0,3})(#{1,6})(\s)", re.MULTILINE)
_AUTOLINK_SCHEME = re.compile(r"\b([a-z][a-z0-9+.-]*):(?=//)", re.IGNORECASE)
_WWW = re.compile(r"\bwww\.", re.IGNORECASE)


def sanitize_rich(text: object) -> str:
    """Make language-model or template text safe for ``st.markdown`` while keeping **bold**/*italic*.

    Links and images are reduced to their label, raw HTML and LaTeX are escaped, headings are demoted to
    plain text, Streamlit ``:color[...]``/``:material/...`` directives are disabled and bare URLs are no
    longer auto-linked. Bold, italic and bullet lists still render.
    """
    s = strip_control_chars("" if text is None else str(text))
    s = s.replace("\\", "\\\\")
    s = _IMAGE.sub(r"\1", s)
    s = _LINK.sub(r"\1", s)
    s = _REF_LINK_DEF.sub("", s)
    s = s.replace("<", "\\<").replace(">", "\\>").replace("$", "\\$").replace("`", "\\`")
    s = _DIRECTIVE.sub(lambda m: "\\:" + m.group(1) + "\\[", s)
    s = _HEADING.sub(lambda m: m.group(1) + "\\" + m.group(2) + m.group(3), s)
    s = _AUTOLINK_SCHEME.sub(lambda m: m.group(1) + "\\:", s)
    s = _WWW.sub(lambda m: m.group(0)[:3] + "\\.", s)
    return s


def safe_url(url: object) -> str:
    """Return ``url`` if it is a short, absolute http(s) URL with a host, else ``""``.

    Rejects ``javascript:``, ``data:``, ``file:`` and every other scheme, embedded credentials, whitespace
    and control characters. Characters that could break out of a Markdown link target are percent-encoded.
    """
    if not isinstance(url, str):
        return ""
    u = url.strip()
    if not u or len(u) > MAX_URL_CHARS or has_control_chars(u, allow_newlines=False) or any(c.isspace() for c in u):
        return ""
    try:
        parts = urlsplit(u)
    except ValueError:
        return ""
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname or "@" in parts.netloc:
        return ""
    return quote(u, safe=":/?#[]!$&'*+,;=%-._~").replace("(", "%28").replace(")", "%29")


def md_link(label: str, url: object) -> str:
    """A Markdown link with an escaped label, or just the escaped label if the URL is not safe."""
    target = safe_url(url)
    text = escape_md(label)
    return f"[{text}]({target})" if target else text


def js_string(text: object) -> str:
    """Encode text as a JavaScript string literal that is safe inside an HTML ``<script>`` block."""
    return (json.dumps("" if text is None else str(text), ensure_ascii=True)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


@dataclass
class FeedInput:
    """Validated Market Shock input. ``errors`` is empty when the item may be added."""
    text: str = ""
    source: str = ""
    url: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_feed_input(text: str, source: str = "", url: str = "", feed_size: int = 0) -> FeedInput:
    """Check a user-pasted feed item before it reaches the Security Gate.

    The gate still judges the *content* (injection, hype, spoofing); this only enforces size, encoding and
    URL-scheme rules so that oversized or malformed input never reaches the pipeline or the language model.
    """
    text, source, url = (text or "").strip(), (source or "").strip(), (url or "").strip()
    errors: list[str] = []
    if not text:
        errors.append("The feed item text is empty.")
    if len(text) > MAX_TEXT_CHARS:
        errors.append(f"The feed item is {len(text):,} characters; the limit is {MAX_TEXT_CHARS:,}.")
    if len(source) > MAX_SOURCE_CHARS:
        errors.append(f"The source name is {len(source)} characters; the limit is {MAX_SOURCE_CHARS}.")
    if len(url) > MAX_URL_CHARS:
        errors.append(f"The link is {len(url)} characters; the limit is {MAX_URL_CHARS}.")
    elif url and not safe_url(url):
        errors.append("The link must be a plain http:// or https:// address.")
    if has_control_chars(text) or has_control_chars(source, allow_newlines=False) or has_control_chars(url, False):
        errors.append("The input contains hidden control characters; please paste plain text.")
    if feed_size >= MAX_FEED_ITEMS:
        errors.append(f"You can add at most {MAX_FEED_ITEMS} items per session; clear the list first.")
    return FeedInput(text=text, source=source, url=safe_url(url) if url else "", errors=errors)


def cooldown_remaining(last_run_at: float | None, now: float, cooldown_s: float = RERUN_COOLDOWN_S) -> float:
    """Seconds the user must still wait before another manual re-run (0.0 = allowed)."""
    if last_run_at is None:
        return 0.0
    elapsed = now - last_run_at
    if elapsed < 0:          # clock went backwards: be safe, allow the run and let the caller reset the stamp
        return 0.0
    return max(0.0, cooldown_s - elapsed)
