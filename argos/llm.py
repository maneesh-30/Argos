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
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

DEFAULTS = {
    #            reader (cheap, high volume)      judge (stronger, one call per stock)
    "anthropic": ("claude-haiku-5-5",            "claude-sonnet-5-5"),
    "openai":    ("gpt-4o-mini",                 "gpt-4o"),
    # Groq free tier (Dec 2026): Llama 3.x models are no longer on it; gpt-oss is (30 RPM, 8K TPM, 200K TPD).
    "groq":      ("openai/gpt-oss-20b",          "openai/gpt-oss-120b"),
    # Google Gemini (Developer API): Flash-Lite reads documents, Flash writes the Judge's thesis.
    "gemini":    ("gemini-3.1-flash-lite",       "gemini-3.5-flash"),
    "ollama":    ("llama3.1",                    "llama3.1"),
}
OPENAI_COMPAT = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "groq":   ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
}
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
# Gemini 2.5 "thinking" tokens are billed and rate-limited as output; the desk's prompts are extraction and
# short synthesis, so thinking is off by default (0). Set ARGOS_GEMINI_THINKING_BUDGET=-1 for dynamic thinking.
GEMINI_THINKING_BUDGET = int(os.getenv("ARGOS_GEMINI_THINKING_BUDGET", "0"))
# Rough USD per 1M tokens (input, output) for the cost meter. Approximate, for display only.
PRICES = {"cheap": (0.25, 1.25), "strong": (3.0, 15.0), "local": (0.0, 0.0)}
# Gemini 3.x uses a thinking *level* instead of a budget; "minimal" keeps latency and token use low.
GEMINI_THINKING_LEVEL = os.getenv("ARGOS_GEMINI_THINKING_LEVEL", "minimal")
MODEL_PRICES = {"gemini-2.5-flash-lite": (0.10, 0.40), "gemini-2.5-flash": (0.30, 2.50),
                "gemini-3.1-flash-lite": (0.10, 0.40), "gemini-3.5-flash": (0.30, 2.50)}  # approximate list prices
USD_INR = 85.0

# --- Rate-limit budget -------------------------------------------------------------------------
# Groq's free tier allows about 8,000 tokens per minute per organisation. We keep a shared sliding
# window of tokens used in the last 60 s and refuse a call that would cross the budget, so the desk
# switches that agent to rules *before* the provider returns 429. Configurable for paid tiers.
TPM_BUDGET = int(os.getenv("ARGOS_LLM_TPM_BUDGET", "7600"))
# Per-provider budgets override TPM_BUDGET. Gemini's free tier allows roughly 250K tokens per minute.
TPM_BUDGETS = {"gemini": int(os.getenv("ARGOS_GEMINI_TPM_BUDGET", "200000"))}
MAX_WAIT_S = float(os.getenv("ARGOS_LLM_MAX_WAIT", "6"))
JUDGE_RESERVE = int(os.getenv("ARGOS_LLM_JUDGE_RESERVE", "1800"))
_WINDOW: deque[tuple[float, int]] = deque()
_LOCK = threading.Lock()


def _used_last_minute(now: float) -> int:
    while _WINDOW and now - _WINDOW[0][0] > 60:
        _WINDOW.popleft()
    return sum(t for _, t in _WINDOW)


def _estimate(system: str, user: str, max_tokens: int) -> int:
    """Rough token estimate: ~4 characters per token for the prompt, plus about half the output cap."""
    return (len(system) + len(user)) // 4 + max_tokens // 2


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)   # one row per agent call: who, model, llm or rules, why

    @property
    def cost_inr(self) -> float:
        return self.cost_usd * USD_INR


def _load_dotenv() -> None:
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                if v and k not in os.environ:
                    os.environ[k] = v


def _gemini_key() -> str:
    return next((os.environ[k] for k in GEMINI_KEYS if os.getenv(k)), "")


def auto_provider() -> str:
    """Provider to use when ARGOS_LLM_PROVIDER is unset or "auto": Gemini, then Groq, then offline."""
    if _gemini_key():
        return "gemini"
    if os.getenv("GROQ_API_KEY"):
        return "groq"
    return "offline"


def _retry_after(r) -> float:
    """Seconds the provider asked us to wait: the retry-after header, or Gemini's RetryInfo.retryDelay ("17s")."""
    try:
        wait = float(r.headers.get("retry-after", "0") or 0)
    except (TypeError, ValueError):
        wait = 0.0
    if wait:
        return wait
    try:
        for d in (r.json().get("error", {}) or {}).get("details", []) or []:
            if str(d.get("@type", "")).endswith("RetryInfo"):
                return float(str(d.get("retryDelay", "0")).rstrip("s") or 0)
    except Exception:
        pass
    return 0.0


class LLM:
    def __init__(self, provider: str | None = None):
        _load_dotenv()
        self.provider = (provider or os.getenv("ARGOS_LLM_PROVIDER") or "auto").strip().lower()
        if self.provider == "auto":
            self.provider = auto_provider()
        self.usage = Usage()
        if self.provider not in DEFAULTS:
            self.provider = "offline"
        if self.provider != "offline":
            cheap, strong = DEFAULTS[self.provider]
            p = self.provider.upper()
            # Provider-specific overrides (ARGOS_GEMINI_READER_MODEL) win over the generic ones (ARGOS_READER_MODEL).
            self.models = {"reader": os.getenv(f"ARGOS_{p}_READER_MODEL") or os.getenv("ARGOS_READER_MODEL") or cheap,
                           "judge": os.getenv(f"ARGOS_{p}_JUDGE_MODEL") or os.getenv("ARGOS_JUDGE_MODEL") or strong}
            if not self._key() and self.provider != "ollama":
                log.warning("No API key for %s; running offline", self.provider)
                self.provider = "offline"
        if self.provider == "offline":
            self.models = {"reader": "rules", "judge": "rules"}

    @property
    def online(self) -> bool:
        return self.provider != "offline"

    @property
    def budget(self) -> int:
        """Tokens per minute this provider may use (shared sliding window)."""
        return TPM_BUDGETS.get(self.provider, TPM_BUDGET)

    def _key(self) -> str:
        if self.provider == "gemini":
            return _gemini_key()
        env = {"anthropic": "ANTHROPIC_API_KEY", **{k: v[1] for k, v in OPENAI_COMPAT.items()}}.get(self.provider)
        return os.getenv(env, "") if env else ""

    def _reserve(self, need: int, keep_free: int = 0) -> bool:
        """Wait briefly for room in the per-minute budget; False if there is none soon.
        `keep_free` tokens are held back for a more important later call (the Judge)."""
        deadline = time.time() + MAX_WAIT_S
        while True:
            with _LOCK:
                now = time.time()
                if _used_last_minute(now) + need + keep_free <= self.budget:
                    _WINDOW.append((now, need))
                    return True
            if time.time() >= deadline:
                return False
            time.sleep(0.5)

    def _settle(self, need: int, actual: int) -> None:
        """Replace the reservation with the real token count once the provider reports it."""
        with _LOCK:
            for i, (ts, t) in enumerate(_WINDOW):
                if t == need:
                    _WINDOW[i] = (ts, actual)
                    break

    def complete(self, system: str, user: str, role: str = "reader", max_tokens: int = 900,
                 timeout: int = 45, agent: str = "", json_mode: bool = False) -> str | None:
        """Return the model's text, or None on any failure (callers then use rules).
        `json_mode` asks providers that support it natively (Gemini) for a JSON-only response."""
        agent = agent or role
        if not self.online:
            return None
        need = _estimate(system, user, max_tokens)
        # The Judge writes the thesis users read first, so other agents leave room for it in the budget:
        # if the minute runs short, a rebuttal falls back to rules, not the Judge.
        keep_free = 0 if role == "judge" else JUDGE_RESERVE
        if not self._reserve(need, keep_free):
            self.usage.trace.append({"agent": agent, "engine": "rules", "model": "-",
                                     "reason": f"token budget ({self.budget}/min) reached; rules used instead"})
            return None
        text = self._call(system, user, role, max_tokens, timeout, agent, need, json_mode)
        if text is None:
            self._settle(need, 0)
        return text

    def _gemini(self, model: str, system: str, user: str, max_tokens: int, timeout: int,
                json_mode: bool) -> tuple[str, int, int]:
        """Google Gemini generateContent over REST. The key travels in a header, never in the URL."""
        import requests
        url = f"{GEMINI_BASE}/models/{model}:generateContent"
        headers = {"content-type": "application/json", "x-goog-api-key": self._key()}
        config: dict = {"temperature": 0, "maxOutputTokens": max_tokens}
        if json_mode:
            config["responseMimeType"] = "application/json"
        if GEMINI_THINKING_BUDGET >= 0 and model.startswith("gemini-2.5"):
            config["thinkingConfig"] = {"thinkingBudget": GEMINI_THINKING_BUDGET}
        elif model.startswith("gemini-3") and GEMINI_THINKING_LEVEL:
            config["thinkingConfig"] = {"thinkingLevel": GEMINI_THINKING_LEVEL}
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": config}
        r = requests.post(url, timeout=timeout, headers=headers, json=body)
        if r.status_code == 429:
            wait = _retry_after(r)
            if 0 < wait <= MAX_WAIT_S:              # one polite retry if the provider asks for a short wait
                time.sleep(wait)
                r = requests.post(url, timeout=timeout, headers=headers, json=body)
        r.raise_for_status()
        data = r.json()
        cands = data.get("candidates") or []
        if not cands:                                 # blocked prompt (promptFeedback.blockReason) or empty reply
            raise ValueError(f"no candidates ({(data.get('promptFeedback') or {}).get('blockReason', 'empty')})")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text:
            raise ValueError(f"empty text (finishReason {cands[0].get('finishReason', '?')})")
        u = data.get("usageMetadata", {}) or {}
        tin = int(u.get("promptTokenCount", 0) or 0)
        tout = int(u.get("candidatesTokenCount", 0) or 0) + int(u.get("thoughtsTokenCount", 0) or 0)
        return text, tin, tout

    def _call(self, system: str, user: str, role: str, max_tokens: int, timeout: int,
              agent: str, need: int, json_mode: bool = False) -> str | None:
        import requests
        model = self.models[role]
        t0 = time.time()
        try:
            if self.provider == "anthropic":
                r = requests.post("https://api.anthropic.com/v1/messages", timeout=timeout, headers={
                    "x-api-key": self._key(), "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json={"model": model, "max_tokens": max_tokens, "system": system,
                          "messages": [{"role": "user", "content": user}], "temperature": 0})
                r.raise_for_status()
                data = r.json()
                text = "".join(b.get("text", "") for b in data.get("content", []))
                u = data.get("usage", {})
                tin, tout = u.get("input_tokens", 0), u.get("output_tokens", 0)
            elif self.provider == "gemini":
                text, tin, tout = self._gemini(model, system, user, max_tokens, timeout, json_mode)
            else:
                base, _ = OPENAI_COMPAT.get(self.provider, (os.getenv("OLLAMA_BASE_URL", "http://localhost:11434") + "/v1", ""))
                headers = {"content-type": "application/json"}
                if self._key():
                    headers["authorization"] = f"Bearer {self._key()}"
                body = {"model": model, "max_tokens": max_tokens, "temperature": 0,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
                if "gpt-oss" in model:
                    # Reasoning tokens count toward the per-minute token limit; keep them low.
                    body["reasoning_effort"] = "low"
                r = requests.post(f"{base}/chat/completions", timeout=timeout, headers=headers, json=body)
                if r.status_code == 429:
                    wait = float(r.headers.get("retry-after", "0") or 0)
                    if 0 < wait <= MAX_WAIT_S:          # one polite retry if the provider asks for a short wait
                        time.sleep(wait)
                        r = requests.post(f"{base}/chat/completions", timeout=timeout, headers=headers, json=body)
                r.raise_for_status()
                data = r.json()
                text = data["choices"][0]["message"]["content"] or ""
                u = data.get("usage", {}) or {}
                tin, tout = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
            tier = "local" if self.provider == "ollama" else ("cheap" if role == "reader" else "strong")
            pin, pout = MODEL_PRICES.get(model, PRICES[tier])
            self.usage.calls += 1
            self.usage.input_tokens += tin
            self.usage.output_tokens += tout
            self.usage.cost_usd += (tin * pin + tout * pout) / 1e6
            self._settle(need, tin + tout)
            self.usage.trace.append({"agent": agent, "engine": "llm", "model": model, "tokens": tin + tout,
                                     "seconds": round(time.time() - t0, 1), "reason": "ok"})
            return text
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            why = "rate limited (429)" if status == 429 else f"{type(exc).__name__}{f' {status}' if status else ''}"
            self.usage.errors.append(f"{self.provider}/{model}: {why}")
            self.usage.trace.append({"agent": agent, "engine": "rules", "model": model,
                                     "reason": f"LLM call failed ({why}); rules used instead"})
            log.warning("LLM call failed (%s); falling back to rules", exc)
            return None
        finally:
            self.usage.seconds += time.time() - t0

    def complete_json(self, system: str, user: str, role: str = "reader", max_tokens: int = 1200,
                      agent: str = ""):
        text = self.complete(system + "\nReply with JSON only.", user, role, max_tokens, agent=agent, json_mode=True)
        if text is None:
            return None
        m = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return None
