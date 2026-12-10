"""Daily AI-call cap: refused past the cap (agents fall back to rules), counted per UTC day, reset next day."""

from datetime import date

import pytest

from argos import llm as L

DAY1, DAY2 = date(2026, 12, 10), date(2026, 12, 11)


class _Resp:
    status_code = 200
    headers: dict = {}

    def raise_for_status(self):
        return None

    def json(self):
        return {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }


@pytest.fixture
def capped(monkeypatch):
    """A Groq client with a fake HTTP layer, a cap of 2 calls/day and a controllable UTC date."""
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    monkeypatch.setattr(L, "_load_dotenv", lambda: None)
    monkeypatch.setattr(L, "JUDGE_RESERVE", 0)
    monkeypatch.setattr(L, "DAILY_LLM_CALLS", 2)
    monkeypatch.setattr(L, "_DAILY", {})
    monkeypatch.setattr(L, "_WINDOW", L.deque())
    posts = []
    monkeypatch.setattr("requests.post", lambda *a, **k: posts.append(1) or _Resp())
    today = {"d": DAY1}
    monkeypatch.setattr(L, "_utc_today", lambda: today["d"])
    return today, posts


def test_calls_under_the_cap_go_through_and_are_counted(capped):
    _, posts = capped
    c = L.LLM("groq")
    assert c.complete("s", "u") == "ok"
    assert L.daily_calls_used() == 1 and len(posts) == 1


def test_call_past_the_cap_is_refused_and_explained(capped):
    _, posts = capped
    c = L.LLM("groq")
    assert [c.complete("s", "u") for _ in range(3)] == ["ok", "ok", None]
    assert len(posts) == 2 and L.daily_calls_used() == 2
    assert c.usage.calls == 2
    assert any("daily AI-call cap (2/day)" in e for e in c.usage.errors)
    last = c.usage.trace[-1]
    assert last["engine"] == "rules" and "daily AI-call cap" in last["reason"]


def test_cap_is_shared_across_clients(capped):
    L.LLM("groq").complete("s", "u")
    L.LLM("groq").complete("s", "u")
    assert L.LLM("groq").complete_json("s", "u") is None


def test_refused_call_releases_its_token_reservation(capped):
    c = L.LLM("groq")
    for _ in range(3):
        c.complete("s", "u")
    assert L._used_last_minute(L.time.time()) == 2 * 15  # only the two real calls remain in the window


def test_cap_resets_on_the_next_utc_day(capped):
    today, posts = capped
    c = L.LLM("groq")
    c.complete("s", "u")
    c.complete("s", "u")
    assert c.complete("s", "u") is None
    today["d"] = DAY2
    assert L.daily_calls_used() == 0
    assert c.complete("s", "u") == "ok" and L.daily_calls_used() == 1 and len(posts) == 3


def test_offline_client_never_touches_the_cap(capped):
    assert L.LLM("offline").complete("s", "u") is None
    assert L.daily_calls_used() == 0


def test_default_cap_comes_from_a_named_constant():
    assert L.DEFAULT_DAILY_LLM_CALLS == 400
    assert L.DAILY_LLM_CALLS > 0


def test_utc_today_is_a_date():
    assert isinstance(L._utc_today(), date)
