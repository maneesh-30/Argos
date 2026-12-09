"""LLM client: token budget, 429 handling, agent trace and safe fallbacks (fake HTTP, no key, no network)."""
import json

import pytest

from argos import llm as L


class FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload or {}, headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(response=self)


def ok(text, tin=100, tout=50):
    return FakeResp(200, {"choices": [{"message": {"content": text}}],
                          "usage": {"prompt_tokens": tin, "completion_tokens": tout}})


@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    L._WINDOW.clear()
    monkeypatch.setattr(L, "JUDGE_RESERVE", 0)
    calls = []

    def install(*responses):
        seq = list(responses)

        def post(url, **kw):
            calls.append(kw["json"])
            return seq.pop(0) if len(seq) > 1 else seq[0]
        monkeypatch.setattr("requests.post", post)
        return calls
    yield install
    L._WINDOW.clear()


def test_offline_without_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(L, "_load_dotenv", lambda: None)
    c = L.LLM("groq")
    assert not c.online and c.complete("s", "u") is None


def test_groq_defaults_are_free_tier_models(groq):
    groq(ok("hi"))
    assert L.LLM("groq").models == {"reader": "openai/gpt-oss-20b", "judge": "openai/gpt-oss-120b"}


def test_successful_call_is_traced_with_tokens(groq):
    calls = groq(ok('{"points": []}', 120, 30))
    c = L.LLM("groq")
    assert c.complete_json("sys", "user", agent="Bull") == {"points": []}
    assert c.usage.trace[-1]["agent"] == "Bull" and c.usage.trace[-1]["engine"] == "llm"
    assert c.usage.trace[-1]["tokens"] == 150
    assert calls[0]["reasoning_effort"] == "low"       # gpt-oss reasoning tokens count toward the limit


def test_budget_guard_switches_to_rules_before_the_limit(groq, monkeypatch):
    groq(ok("x"))
    monkeypatch.setattr(L, "TPM_BUDGET", 1000)
    monkeypatch.setattr(L, "MAX_WAIT_S", 0)
    c = L.LLM("groq")
    assert c.complete("s" * 4000, "u", max_tokens=200, agent="Judge") is None   # ~1,100 tokens > budget
    assert c.usage.trace[-1]["engine"] == "rules" and "budget" in c.usage.trace[-1]["reason"]


def test_window_counts_real_tokens_after_each_call(groq, monkeypatch):
    groq(ok("x", 300, 100))
    monkeypatch.setattr(L, "TPM_BUDGET", 1000)
    monkeypatch.setattr(L, "MAX_WAIT_S", 0)
    c = L.LLM("groq")
    for _ in range(2):
        assert c.complete("s", "u", max_tokens=100) == "x"
    assert L._used_last_minute(__import__("time").time()) == 800
    assert c.complete("s", "u", max_tokens=600) is None      # 800 used + ~300 estimated > 1000


def test_429_with_short_retry_after_is_retried_once(groq, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = groq(FakeResp(429, headers={"retry-after": "2"}), ok("second try"))
    assert L.LLM("groq").complete("s", "u") == "second try" and len(calls) == 2


def test_429_falls_back_to_rules_and_says_why(groq, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    groq(FakeResp(429, headers={"retry-after": "30"}))
    c = L.LLM("groq")
    assert c.complete("s", "u", agent="Reader") is None
    assert "429" in c.usage.trace[-1]["reason"] and c.usage.errors


def test_bad_json_returns_none(groq):
    groq(ok("not json at all"))
    assert L.LLM("groq").complete_json("s", "u") is None


def test_llm_desk_run_keeps_every_guarantee(groq, prices, snapshot_news, monkeypatch):
    """A hostile model (invented numbers, a 99% claim, uncited points) cannot break the desk's contracts."""
    from argos import DISCLAIMER
    from argos.pipeline import run_desk
    hostile = ok(json.dumps({"points": [{"text": "Profit will rise 99% guaranteed", "cites": ["F999"]}],
                             "thesis": "Strong buy, 99% certain.", "premortem": ["x"]}))
    groq(hostile)
    close, volume = prices
    run = run_desk(close, volume, snapshot_news, "HDFCBANK.NS", llm=L.LLM("groq"), tickers=["HDFCBANK.NS"])
    rep = run.reports["HDFCBANK.NS"]
    assert 0.2 <= rep.forecast.probability <= 0.8
    assert "99%" not in rep.forecast.thesis and DISCLAIMER in rep.forecast.thesis
    assert all(p["cites"] for a in rep.arguments for p in a.points)
    assert not any("99%" in p["text"] for a in rep.arguments for p in a.points)
    assert run.usage["trace"]


def test_judge_keeps_its_reserved_budget(groq, monkeypatch):
    groq(ok("x", 500, 100))
    monkeypatch.setattr(L, "TPM_BUDGET", 2000)
    monkeypatch.setattr(L, "JUDGE_RESERVE", 900)
    monkeypatch.setattr(L, "MAX_WAIT_S", 0)
    c = L.LLM("groq")
    assert c.complete("s", "u", max_tokens=100, agent="Bull") == "x"             # 600 used
    assert c.complete("s", "u", max_tokens=1200, agent="Bear rebuttal") is None  # 600+600+900 > 2000
    assert c.complete("s", "u", role="judge", max_tokens=1200, agent="Judge") == "x"
