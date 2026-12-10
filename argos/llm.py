"""One small, provider-agnostic LLM client (plain HTTP, no SDKs).

ARGOS_LLM_PROVIDER = auto | offline | anthropic | openai | groq | gemini | ollama
Unset or "auto" picks Google Gemini if GEMINI_API_KEY / GOOGLE_API_KEY is present, else Groq if
GROQ_API_KEY is present, else offline. Gemini is called through its native REST API
(generativelanguage.googleapis.com, key in the x-goog-api-key header, JSON mode via responseMimeType).
In offline mode every agent falls back to deterministic rules, so the desk
always runs end to end (and the live demo never shows an API error).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import requests

log = logging.getLogger(__name__)

OFFLINE = "offline"
DEFAULTS = {
    #            reader (cheap, high volume)      judge (stronger, one call per stock)
    "anthropic": ("claude-haiku-5-5", "claude-sonnet-5-5"),
    "openai": ("gpt-4o-mini", "gpt-4o"),
    # Groq free tier (Dec 2026): Llama 3.x models are no longer on it; gpt-oss is (30 RPM, 8K TPM, 200K TPD).
    "groq": ("openai/gpt-oss-20b", "openai/gpt-oss-120b"),
    # Google Gemini (Developer API): Flash-Lite reads documents, Flash writes the Judge's thesis.
    "gemini": ("gemini-3.1-flash-lite", "gemini-3.5-flash"),
    "ollama": ("llama3.1", "llama3.1"),
}
OPENAI_COMPAT = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
}
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"
OLLAMA_DEFAULT_URL = "http://localhost:11434"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
# Gemini 2.5 "thinking" tokens are billed and rate-limited as output; the desk's prompts are extraction and
# short synthesis, so thinking is off by default (0). Set ARGOS_GEMINI_THINKING_BUDGET=-1 for dynamic thinking.
GEMINI_THINKING_BUDGET = int(os.getenv("ARGOS_GEMINI_THINKING_BUDGET", "0"))
# Rough USD per 1M tokens (input, output) for the cost meter. Approximate, for display only.
PRICES = {"cheap": (0.25, 1.25), "strong": (3.0, 15.0), "local": (0.0, 0.0)}
# Gemini 3.x uses a thinking *level* instead of a budget; "minimal" keeps latency and token use low.
GEMINI_THINKING_LEVEL = os.getenv("ARGOS_GEMINI_THINKING_LEVEL", "minimal")
MODEL_PRICES = {
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.30, 2.50),
}  # approximate list prices
USD_INR = 85.0
TOKENS_PER_MILLION = 1e6
HTTP_TOO_MANY_REQUESTS = 429

# --- Rate-limit budget -------------------------------------------------------------------------
# Groq's free tier allows about 8,000 tokens per minute per organisation. We keep a shared sliding
# window of tokens used in the last 60 s and refuse a call that would cross the budget, so the desk
# switches that agent to rules *before* the provider returns 429. Configurable for paid tiers.
TPM_BUDGET = int(os.getenv("ARGOS_LLM_TPM_BUDGET", "7600"))
# Per-provider budgets override TPM_BUDGET. Gemini's free tier allows roughly 250K tokens per minute.
TPM_BUDGETS = {"gemini": int(os.getenv("ARGOS_GEMINI_TPM_BUDGET", "200000"))}
MAX_WAIT_S = float(os.getenv("ARGOS_LLM_MAX_WAIT", "6"))
JUDGE_RESERVE = int(os.getenv("ARGOS_LLM_JUDGE_RESERVE", "1800"))
WINDOW_SECONDS = 60  # the sliding window the per-minute budget is measured over
RESERVE_POLL_S = 0.5  # how often a waiting call re-checks the window
CHARS_PER_TOKEN = 4  # rough prompt size estimate
_WINDOW: deque[tuple[float, int]] = deque()
_LOCK = threading.Lock()

# --- Daily call cap ----------------------------------------------------------------------------
# The public demo shares one free Gemini key. A process-wide cap on model calls per UTC day keeps a busy
# day (or a bot) from exhausting the free quota; past the cap every agent falls back to the rules engine.
DEFAULT_DAILY_LLM_CALLS = 400
DAILY_LLM_CALLS = int(os.getenv("ARGOS_DAILY_LLM_CALLS", str(DEFAULT_DAILY_LLM_CALLS)))
_DAILY: dict[date, int] = {}  # calls made per UTC day (only today's entry is kept)

Completion = tuple[str, int, int]  # (text, input tokens, output tokens)


def _used_last_minute(now: float) -> int:
    """Tokens spent inside the sliding window; drops entries older than the window as a side effect."""
    while _WINDOW and now - _WINDOW[0][0] > WINDOW_SECONDS:
        _WINDOW.popleft()
    return sum(t for _, t in _WINDOW)


def _utc_today() -> date:
    """Today's date in UTC: the daily cap resets at UTC midnight (tests monkeypatch this)."""
    return datetime.now(UTC).date()


def _take_daily_call() -> bool:
    """Count one model call against today's cap; False (and nothing counted) once the cap is reached."""
    today = _utc_today()
    with _LOCK:
        if today not in _DAILY:
            _DAILY.clear()
            _DAILY[today] = 0
        if _DAILY[today] >= DAILY_LLM_CALLS:
            return False
        _DAILY[today] += 1
        return True


def daily_calls_used() -> int:
    """Model calls counted so far today (UTC), for display and tests."""
    with _LOCK:
        return _DAILY.get(_utc_today(), 0)


def _estimate(system: str, user: str, max_tokens: int) -> int:
    """Rough token estimate: ~4 characters per token for the prompt, plus about half the output cap."""
    return (len(system) + len(user)) // CHARS_PER_TOKEN + max_tokens // 2


@dataclass
class Usage:
    """Running totals for one desk run, shown in the cost meter and the per-agent trace."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(
        default_factory=list
    )  # one row per agent call: who, model, llm or rules, why

    @property
    def cost_inr(self) -> float:
        """Cost in rupees, because the audience is Indian retail investors."""
        return self.cost_usd * USD_INR


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from the repo's .env without overriding the real environment (no extra dependency)."""
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                if v and k not in os.environ:
                    os.environ[k] = v


def _gemini_key() -> str:
    """First Gemini key found among the accepted variable names, or ""."""
    return next((os.environ[k] for k in GEMINI_KEYS if os.getenv(k)), "")


def auto_provider() -> str:
    """Provider to use when ARGOS_LLM_PROVIDER is unset or "auto": Gemini, then Groq, then offline."""
    if _gemini_key():
        return "gemini"
    if os.getenv("GROQ_API_KEY"):
        return "groq"
    return OFFLINE


def _header_retry_after(r: requests.Response) -> float:
    """The standard retry-after header in seconds; 0 if absent or unparseable."""
    try:
        return float(r.headers.get("retry-after", "0") or 0)
    except (TypeError, ValueError):
        return 0.0


def _retry_info_delay(r: requests.Response) -> float:
    """Gemini's RetryInfo.retryDelay ("17s") from the error body; 0 if absent or malformed."""
    try:
        for d in (r.json().get("error", {}) or {}).get("details", []) or []:
            if str(d.get("@type", "")).endswith("RetryInfo"):
                return float(str(d.get("retryDelay", "0")).rstrip("s") or 0)
    except (ValueError, TypeError, AttributeError) as exc:  # unreadable error body: use the default wait
        log.debug("RetryInfo not readable: %s", exc)
    return 0.0


def _retry_after(r: requests.Response) -> float:
    """Seconds the provider asked us to wait: the retry-after header, or Gemini's RetryInfo.retryDelay ("17s")."""
    return _header_retry_after(r) or _retry_info_delay(r)


def _raw_retry_after(r: requests.Response) -> float:
    """OpenAI-compatible retry-after header; a malformed value raises and is reported as a failed call."""
    return float(r.headers.get("retry-after", "0") or 0)


def _post_with_one_retry(
    url: str,
    timeout: int,
    headers: dict[str, str],
    body: dict[str, Any],
    wait_for: Callable[[requests.Response], float],
) -> requests.Response:
    """POST once; on 429 with a short requested wait, sleep and retry exactly once (polite, bounded latency)."""
    import requests

    r = requests.post(url, timeout=timeout, headers=headers, json=body)
    if r.status_code == HTTP_TOO_MANY_REQUESTS:
        wait = wait_for(r)
        if 0 < wait <= MAX_WAIT_S:
            time.sleep(wait)
            r = requests.post(url, timeout=timeout, headers=headers, json=body)
    r.raise_for_status()
    return r


def _resolve_provider(provider: str | None) -> str:
    """Normalise the requested provider; "auto" picks from available keys and unknown names mean offline."""
    name = (provider or os.getenv("ARGOS_LLM_PROVIDER") or "auto").strip().lower()
    if name == "auto":
        name = auto_provider()
    return name if name in DEFAULTS else OFFLINE


def _configured_models(provider: str) -> dict[str, str]:
    """Reader/judge models: provider-specific env (ARGOS_GEMINI_READER_MODEL) beats generic, which beats defaults."""
    cheap, strong = DEFAULTS[provider]
    p = provider.upper()
    return {
        "reader": os.getenv(f"ARGOS_{p}_READER_MODEL") or os.getenv("ARGOS_READER_MODEL") or cheap,
        "judge": os.getenv(f"ARGOS_{p}_JUDGE_MODEL") or os.getenv("ARGOS_JUDGE_MODEL") or strong,
    }


def _gemini_config(model: str, max_tokens: int, json_mode: bool) -> dict[str, Any]:
    """generationConfig: deterministic, optional JSON mode, and the cheapest thinking setting for the model family."""
    config: dict[str, Any] = {"temperature": 0, "maxOutputTokens": max_tokens}
    if json_mode:
        config["responseMimeType"] = "application/json"
    if GEMINI_THINKING_BUDGET >= 0 and model.startswith("gemini-2.5"):
        config["thinkingConfig"] = {"thinkingBudget": GEMINI_THINKING_BUDGET}
    elif model.startswith("gemini-3") and GEMINI_THINKING_LEVEL:
        config["thinkingConfig"] = {"thinkingLevel": GEMINI_THINKING_LEVEL}
    return config


def _gemini_text(data: dict[str, Any]) -> str:
    """Answer text of the first candidate (thought parts excluded); raises on blocked or empty replies."""
    cands = data.get("candidates") or []
    if not cands:  # blocked prompt (promptFeedback.blockReason) or empty reply
        raise ValueError(f"no candidates ({(data.get('promptFeedback') or {}).get('blockReason', 'empty')})")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        raise ValueError(f"empty text (finishReason {cands[0].get('finishReason', '?')})")
    return text


def _gemini_tokens(data: dict[str, Any]) -> tuple[int, int]:
    """(input, output) tokens; thinking tokens are billed as output, so they count toward it."""
    u = data.get("usageMetadata", {}) or {}
    tin = int(u.get("promptTokenCount", 0) or 0)
    tout = int(u.get("candidatesTokenCount", 0) or 0) + int(u.get("thoughtsTokenCount", 0) or 0)
    return tin, tout


def _parse_gemini(data: dict[str, Any]) -> Completion:
    """Text and token counts from a generateContent reply; raises on blocked or empty replies so rules take over."""
    text = _gemini_text(data)
    return (text, *_gemini_tokens(data))


def _failure_reason(exc: Exception) -> str:
    """Short, user-facing reason for a failed call (rate limit called out explicitly)."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == HTTP_TOO_MANY_REQUESTS:
        return "rate limited (429)"
    return f"{type(exc).__name__}{f' {status}' if status else ''}"


class LLM:
    """Provider-agnostic client with a shared token budget; every failure degrades to rules, never raises."""

    def __init__(self, provider: str | None = None):
        """Pick the provider and models; fall back to offline when the provider needs a key that is missing."""
        _load_dotenv()
        self.usage = Usage()
        self.provider = _resolve_provider(provider)
        if self.online and not self._key() and self.provider != "ollama":
            log.warning("No API key for %s; running offline", self.provider)
            self.provider = OFFLINE
        self.models = (
            _configured_models(self.provider) if self.online else {"reader": "rules", "judge": "rules"}
        )

    @property
    def online(self) -> bool:
        """True when calls go to a model rather than the deterministic rules."""
        return self.provider != OFFLINE

    @property
    def budget(self) -> int:
        """Tokens per minute this provider may use (shared sliding window)."""
        return TPM_BUDGETS.get(self.provider, TPM_BUDGET)

    def _key(self) -> str:
        """API key for the current provider, or "" (Ollama needs none)."""
        if self.provider == "gemini":
            return _gemini_key()
        env = {"anthropic": ANTHROPIC_KEY_ENV, **{k: v[1] for k, v in OPENAI_COMPAT.items()}}.get(
            self.provider
        )
        return os.getenv(env, "") if env else ""

    def _reserve(self, need: int, keep_free: int = 0) -> bool:
        """Wait briefly for room in the per-minute budget; False if there is none soon.

        `keep_free` tokens are held back for a more important later call (the Judge).
        """
        deadline = time.time() + MAX_WAIT_S
        while True:
            with _LOCK:
                now = time.time()
                if _used_last_minute(now) + need + keep_free <= self.budget:
                    _WINDOW.append((now, need))
                    return True
            if time.time() >= deadline:
                return False
            time.sleep(RESERVE_POLL_S)

    def _settle(self, need: int, actual: int) -> None:
        """Replace the reservation with the real token count once the provider reports it."""
        with _LOCK:
            for i, (ts, t) in enumerate(_WINDOW):
                if t == need:
                    _WINDOW[i] = (ts, actual)
                    break

    def _refuse(self, agent: str, reason: str) -> None:
        """Trace a call that was never sent (budget or daily cap), so the agent's row explains the fallback."""
        self.usage.trace.append({"agent": agent, "engine": "rules", "model": "-", "reason": reason})

    def complete(
        self,
        system: str,
        user: str,
        role: str = "reader",
        max_tokens: int = 900,
        timeout: int = 45,
        agent: str = "",
        json_mode: bool = False,
    ) -> str | None:
        """Return the model's text, or None on any failure (callers then use rules).

        `json_mode` asks providers that support it natively (Gemini) for a JSON-only response.
        """
        agent = agent or role
        if not self.online:
            return None
        need = _estimate(system, user, max_tokens)
        # The Judge writes the thesis users read first, so other agents leave room for it in the budget:
        # if the minute runs short, a rebuttal falls back to rules, not the Judge.
        keep_free = 0 if role == "judge" else JUDGE_RESERVE
        if not self._reserve(need, keep_free):
            self._refuse(agent, f"token budget ({self.budget}/min) reached; rules used instead")
            return None
        if not _take_daily_call():
            self._settle(need, 0)
            why = f"daily AI-call cap ({DAILY_LLM_CALLS}/day) reached"
            self.usage.errors.append(f"{self.provider}: {why}")
            self._refuse(agent, f"{why}; rules used instead")
            return None
        text = self._call(system, user, role, max_tokens, timeout, agent, need, json_mode)
        if text is None:
            self._settle(need, 0)
        return text

    def _anthropic(self, model: str, system: str, user: str, max_tokens: int, timeout: int) -> Completion:
        """Anthropic Messages API over REST."""
        import requests

        r = requests.post(
            ANTHROPIC_URL,
            timeout=timeout,
            headers={
                "x-api-key": self._key(),
                "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": max_tokens,
                "system": system,
                "messages": [{"role": "user", "content": user}],
                "temperature": 0,
            },
        )
        r.raise_for_status()
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []))
        u = data.get("usage", {})
        return text, u.get("input_tokens", 0), u.get("output_tokens", 0)

    def _gemini(
        self, model: str, system: str, user: str, max_tokens: int, timeout: int, json_mode: bool
    ) -> Completion:
        """Google Gemini generateContent over REST. The key travels in a header, never in the URL."""
        url = f"{GEMINI_BASE}/models/{model}:generateContent"
        headers = {"content-type": "application/json", "x-goog-api-key": self._key()}
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": _gemini_config(model, max_tokens, json_mode),
        }
        r = _post_with_one_retry(url, timeout, headers, body, _retry_after)
        return _parse_gemini(r.json())

    def _openai_compat(self, model: str, system: str, user: str, max_tokens: int, timeout: int) -> Completion:
        """OpenAI-style /chat/completions (OpenAI, Groq, Ollama)."""
        default_base = os.getenv("OLLAMA_BASE_URL", OLLAMA_DEFAULT_URL) + "/v1"
        base, _ = OPENAI_COMPAT.get(self.provider, (default_base, ""))
        headers = {"content-type": "application/json"}
        if self._key():
            headers["authorization"] = f"Bearer {self._key()}"
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if "gpt-oss" in model:
            # Reasoning tokens count toward the per-minute token limit; keep them low.
            body["reasoning_effort"] = "low"
        r = _post_with_one_retry(f"{base}/chat/completions", timeout, headers, body, _raw_retry_after)
        data = r.json()
        text = data["choices"][0]["message"]["content"] or ""
        u = data.get("usage", {}) or {}
        return text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0)

    def _request(
        self, model: str, system: str, user: str, max_tokens: int, timeout: int, json_mode: bool
    ) -> Completion:
        """Dispatch to the provider's wire format."""
        if self.provider == "anthropic":
            return self._anthropic(model, system, user, max_tokens, timeout)
        if self.provider == "gemini":
            return self._gemini(model, system, user, max_tokens, timeout, json_mode)
        return self._openai_compat(model, system, user, max_tokens, timeout)

    def _prices(self, model: str, role: str) -> tuple[float, float]:
        """USD per 1M (input, output) tokens: the model's list price if known, else the tier estimate."""
        tier = "local" if self.provider == "ollama" else ("cheap" if role == "reader" else "strong")
        return MODEL_PRICES.get(model, PRICES[tier])

    def _record_success(
        self, model: str, role: str, agent: str, need: int, tin: int, tout: int, t0: float
    ) -> None:
        """Update usage totals, settle the budget reservation and trace the call."""
        pin, pout = self._prices(model, role)
        self.usage.calls += 1
        self.usage.input_tokens += tin
        self.usage.output_tokens += tout
        self.usage.cost_usd += (tin * pin + tout * pout) / TOKENS_PER_MILLION
        self._settle(need, tin + tout)
        self.usage.trace.append(
            {
                "agent": agent,
                "engine": "llm",
                "model": model,
                "tokens": tin + tout,
                "seconds": round(time.time() - t0, 1),
                "reason": "ok",
            }
        )

    def _record_failure(self, model: str, agent: str, exc: Exception) -> None:
        """Log the error and trace that this agent fell back to rules, with the reason."""
        why = _failure_reason(exc)
        self.usage.errors.append(f"{self.provider}/{model}: {why}")
        self.usage.trace.append(
            {
                "agent": agent,
                "engine": "rules",
                "model": model,
                "reason": f"LLM call failed ({why}); rules used instead",
            }
        )
        log.warning("LLM call failed (%s); falling back to rules", exc)

    def _call(
        self,
        system: str,
        user: str,
        role: str,
        max_tokens: int,
        timeout: int,
        agent: str,
        need: int,
        json_mode: bool = False,
    ) -> str | None:
        """One provider call with accounting; any exception becomes None so the agent uses rules."""
        model = self.models[role]
        t0 = time.time()
        try:
            text, tin, tout = self._request(model, system, user, max_tokens, timeout, json_mode)
            self._record_success(model, role, agent, need, tin, tout, t0)
            return text
        except Exception as exc:
            self._record_failure(model, agent, exc)
            return None
        finally:
            self.usage.seconds += time.time() - t0

    def complete_json(
        self, system: str, user: str, role: str = "reader", max_tokens: int = 1200, agent: str = ""
    ) -> Any:
        """Parsed JSON object/array from the model, or None if the call failed or the reply has no valid JSON."""
        text = self.complete(
            system + "\nReply with JSON only.", user, role, max_tokens, agent=agent, json_mode=True
        )
        if text is None:
            return None
        m = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return None
