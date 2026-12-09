"""Live corroboration, tested with a stubbed news search (no network)."""

from argos.guard import corroborate
from argos.models import Document


def _doc(source, text):
    return Document(id=source, title=text, text=text, source=source, source_type="major_media")


def test_counts_only_credible_independent_outlets(monkeypatch):
    found = [
        _doc("Reuters", "Infosys CFO arrested in probe"),
        _doc("Livemint", "Infosys CFO arrested, say police"),
        _doc("Random Blog", "Infosys CFO arrested!!"),
        _doc("Business Standard", "TCS wins deal"),
    ]
    monkeypatch.setattr("argos.data.news.fetch_rss", lambda *a, **k: found)
    assert corroborate.live_search("INFY.NS", "CFO arrested") == {"Reuters", "Livemint"}


def test_original_outlet_does_not_corroborate_itself(monkeypatch):
    monkeypatch.setattr(
        "argos.data.news.fetch_rss", lambda *a, **k: [_doc("Reuters", "Infosys CFO arrested")]
    )
    assert corroborate.live_search("INFY.NS", "arrested", exclude={"Reuters"}) == set()


def test_network_failure_means_not_corroborated(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError

    monkeypatch.setattr("argos.data.news.fetch_rss", boom)
    assert corroborate.live_search("INFY.NS", "fraud") == set()


def test_unknown_ticker_is_not_searched():
    assert (
        corroborate.live_search(None, "fraud") == set()
        and corroborate.live_search("XYZ.NS", "fraud") == set()
    )
