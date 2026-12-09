"""Google Gemini provider: request shape, JSON mode, token accounting, trace, 429 and malformed-reply fallbacks,
and provider auto-pick. Fake HTTP only: no real key, no network."""

import pytest

from argos import llm as L

FAKE_KEY = "fake-gemini-key-not-real"


class FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload or {}, headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(response=self)


def ok(text, tin=100, tout=50, thoughts=0):
    usage = {"promptTokenCount": tin, "candidatesTokenCount": tout, "totalTokenCount": tin + tout + thoughts}
    if thoughts:
        usage["thoughtsTokenCount"] = thoughts
    return FakeResp(
        200,
        {
            "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": usage,
        },
    )


@pytest.fixture
def clean_env(monkeypatch):
    """No provider keys from the developer's shell or .env leak into these tests."""
    monkeypatch.setattr(L, "_load_dotenv", lambda: None)
    for k in (
        "ARGOS_LLM_PROVIDER",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GROQ_API_KEY",
        "ARGOS_READER_MODEL",
        "ARGOS_JUDGE_MODEL",
        "ARGOS_GEMINI_READER_MODEL",
        "ARGOS_GEMINI_JUDGE_MODEL",
    ):
        monkeypatch.delenv(k, raising=False)
    L._WINDOW.clear()
    yield monkeypatch
    L._WINDOW.clear()


@pytest.fixture
def gemini(clean_env):
    clean_env.setenv("GEMINI_API_KEY", FAKE_KEY)
    clean_env.setattr(L, "JUDGE_RESERVE", 0)
    calls = []

    def install(*responses):
        seq = list(responses)

        def post(url, **kw):
            calls.append({"url": url, **kw})
            return seq.pop(0) if len(seq) > 1 else seq[0]

        clean_env.setattr("requests.post", post)
        return calls

    return install


def test_defaults_and_overrides(gemini, monkeypatch):
    gemini(ok("hi"))
    assert L.LLM("gemini").models == {"reader": "gemini-3.1-flash-lite", "judge": "gemini-3.5-flash"}
    monkeypatch.setenv("ARGOS_GEMINI_JUDGE_MODEL", "gemini-2.5-pro")
    assert L.LLM("gemini").models["judge"] == "gemini-2.5-pro"


def test_request_shape_key_in_header_not_url(gemini):
    calls = gemini(ok("hello"))
    c = L.LLM("gemini")
    assert c.complete("be brief", "say hi", role="judge", max_tokens=64) == "hello"
    call = calls[0]
    assert (
        call["url"]
        == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash:generateContent"
    )
    assert FAKE_KEY not in call["url"] and "key=" not in call["url"]
    assert call["headers"]["x-goog-api-key"] == FAKE_KEY
    body = call["json"]
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "say hi"}]}]
    cfg = body["generationConfig"]
    assert cfg["maxOutputTokens"] == 64 and cfg["temperature"] == 0
    assert "responseMimeType" not in cfg  # plain text unless JSON is asked for
    assert cfg["thinkingConfig"] == {"thinkingLevel": "minimal"}  # Gemini 3: minimal thinking by default


def test_google_api_key_is_accepted(clean_env):
    clean_env.setenv("GOOGLE_API_KEY", FAKE_KEY)
    c = L.LLM("gemini")
    assert c.online and c._key() == FAKE_KEY


def test_json_mode_and_parse(gemini):
    calls = gemini(ok('{"points": [{"text": "a", "cites": ["F1"]}]}'))
    c = L.LLM("gemini")
    assert c.complete_json("sys", "user", agent="Bull") == {"points": [{"text": "a", "cites": ["F1"]}]}
    assert calls[0]["json"]["generationConfig"]["responseMimeType"] == "application/json"


def test_token_accounting_and_trace(gemini):
    gemini(ok("x", tin=120, tout=30, thoughts=10))
    c = L.LLM("gemini")
    assert c.complete("s", "u", agent="Reader") == "x"
    assert c.usage.calls == 1 and c.usage.input_tokens == 120 and c.usage.output_tokens == 40
    assert c.usage.cost_usd == pytest.approx((120 * 0.10 + 40 * 0.40) / 1e6)
    row = c.usage.trace[-1]
    assert set(row) == {"agent", "engine", "model", "tokens", "seconds", "reason"}
    assert row["agent"] == "Reader" and row["engine"] == "llm" and row["model"] == "gemini-3.1-flash-lite"
    assert row["tokens"] == 160 and row["reason"] == "ok"
    assert L._used_last_minute(__import__("time").time()) == 160  # window settled to real usage


def test_gemini_has_its_own_larger_budget(gemini, monkeypatch):
    gemini(ok("x"))
    monkeypatch.setattr(L, "TPM_BUDGET", 1000)  # Groq-sized budget does not apply
    monkeypatch.setattr(L, "MAX_WAIT_S", 0)
    c = L.LLM("gemini")
    assert c.budget == L.TPM_BUDGETS["gemini"] > 100_000
    assert c.complete("s" * 4000, "u", max_tokens=200) == "x"
    monkeypatch.setitem(L.TPM_BUDGETS, "gemini", 500)
    assert c.complete("s" * 4000, "u", max_tokens=200, agent="Judge") is None
    assert c.usage.trace[-1]["engine"] == "rules" and "500/min" in c.usage.trace[-1]["reason"]


def test_429_with_retry_info_is_retried_once(gemini, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    limited = FakeResp(
        429,
        {
            "error": {
                "code": 429,
                "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "2s"}],
            }
        },
    )
    calls = gemini(limited, ok("second try"))
    assert L.LLM("gemini").complete("s", "u") == "second try" and len(calls) == 2


def test_429_long_wait_falls_back_to_rules(gemini, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = gemini(
        FakeResp(
            429,
            {
                "error": {
                    "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "40s"}]
                }
            },
        )
    )
    c = L.LLM("gemini")
    assert c.complete("s", "u", agent="Bear") is None and len(calls) == 1
    assert c.usage.trace[-1]["engine"] == "rules" and "429" in c.usage.trace[-1]["reason"]
    assert c.usage.errors and c.usage.errors[0].startswith("gemini/")
    assert L._used_last_minute(__import__("time").time()) == 0  # failed call frees its reservation


@pytest.mark.parametrize(
    "payload",
    [
        {},  # no candidates
        {"promptFeedback": {"blockReason": "SAFETY"}},  # blocked prompt
        {"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]},  # empty text
        {"candidates": "garbage"},  # wrong type
    ],
)
def test_malformed_response_returns_none(gemini, payload):
    gemini(FakeResp(200, payload))
    c = L.LLM("gemini")
    assert c.complete("s", "u") is None
    assert c.usage.trace[-1]["engine"] == "rules" and c.usage.calls == 0


def test_network_error_returns_none(gemini, monkeypatch):
    import requests

    def boom(url, **kw):
        raise requests.ConnectionError("no network")

    gemini(ok("unused"))
    monkeypatch.setattr("requests.post", boom)
    c = L.LLM("gemini")
    assert c.complete_json("s", "u") is None and "ConnectionError" in c.usage.trace[-1]["reason"]


def test_bad_json_returns_none(gemini):
    gemini(ok("not json at all"))
    assert L.LLM("gemini").complete_json("s", "u") is None


def test_auto_pick_prefers_gemini_then_groq_then_offline(clean_env):
    assert L.LLM().provider == "offline"
    clean_env.setenv("GROQ_API_KEY", "fake-groq")
    assert L.LLM().provider == "groq"
    clean_env.setenv("GOOGLE_API_KEY", FAKE_KEY)
    assert L.LLM().provider == "gemini"
    clean_env.setenv("ARGOS_LLM_PROVIDER", "auto")
    assert L.LLM().provider == "gemini"
    clean_env.setenv("ARGOS_LLM_PROVIDER", "groq")  # an explicit choice always wins
    assert L.LLM().provider == "groq"
    clean_env.setenv("ARGOS_LLM_PROVIDER", "offline")
    assert L.LLM().provider == "offline"


def test_gemini_without_key_runs_offline(clean_env):
    c = L.LLM("gemini")
    assert not c.online and c.complete("s", "u") is None
