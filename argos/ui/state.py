"""Session-state helpers; keeping the keys in one place stops the tabs from inventing their own."""
from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any, cast

import streamlit as st

from argos.models import Document
from argos.pipeline import DeskRun
from argos.ui_safety import cooldown_remaining

FEED_KEY = "feed"            # user-added Documents (as dicts)
RUN_KEY = "run"              # the latest DeskRun
PREV_KEY = "prev"            # previous probabilities for before/after
LAST_RUN_KEY = "last_run_at"  # monotonic time of the last analysis run (re-run cooldown)


def _defaults() -> dict[str, Any]:
    """Fresh values per session: a shared module-level list would leak one user's feed into another's."""
    return {FEED_KEY: [], RUN_KEY: None, PREV_KEY: None, LAST_RUN_KEY: None}


def init_state() -> None:
    """Create every key once per session so later code can read them without guards."""
    for key, value in _defaults().items():
        st.session_state.setdefault(key, value)


def feed() -> list[dict[str, Any]]:
    """The user's Market Shock items, kept as dicts so they survive reruns unchanged."""
    return cast(list[dict[str, Any]], st.session_state[FEED_KEY])


def add_to_feed(doc: Document) -> None:
    """Append an item the user added (presets or the form)."""
    feed().append(asdict(doc))


def clear_feed() -> None:
    """Drop every user-added item."""
    st.session_state[FEED_KEY] = []


def current_run() -> DeskRun | None:
    """The latest desk run, or None before the first one."""
    return cast("DeskRun | None", st.session_state[RUN_KEY])


def set_run(run: DeskRun) -> None:
    """Store a fresh run and stamp the time for the re-run cooldown."""
    st.session_state[RUN_KEY] = run
    st.session_state[LAST_RUN_KEY] = time.monotonic()


def previous_probabilities() -> dict[str, float]:
    """Probabilities from the run before the current one ({} on the first run)."""
    return cast(dict[str, float], st.session_state[PREV_KEY] or {})


def remember_probabilities(run: DeskRun) -> None:
    """Keep the outgoing run's numbers so the next one can show the before/after change."""
    st.session_state[PREV_KEY] = {t: r.forecast.probability for t, r in run.reports.items()}


def cooldown_wait() -> float:
    """Seconds left before a manual re-run is allowed; protects the shared AI quota."""
    return cooldown_remaining(st.session_state[LAST_RUN_KEY], time.monotonic())
