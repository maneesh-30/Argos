"""Confidence engine: base rate + bounded, cited contributions; humility shrink; 20-80% cap."""
import pytest

from argos.data.market import market_reaction
from argos.models import Contribution
from argos.scoring import disagreement, label, probability


def test_no_evidence_returns_base_rate_shrunk_toward_half():
    p, _ = probability(0.6, [], 0.2)
    assert 0.5 <= p <= 0.6


@pytest.mark.parametrize("delta", [-90.0, -30.0, 30.0, 90.0])
def test_probability_always_within_20_80(delta):
    p, _ = probability(0.5, [Contribution("x", delta)], 0.25)
    assert 0.2 <= p <= 0.8


def test_conflicting_evidence_shrinks_confidence():
    one_sided, _ = probability(0.5, [Contribution("a", 8.0)], 0.2)
    split, _ = probability(0.5, [Contribution("a", 8.0), Contribution("b", -6.0)], 0.2)
    assert abs(split - 0.5) < abs(one_sided - 0.5)


def test_higher_volatility_means_more_humility():
    calm, _ = probability(0.5, [Contribution("a", 10.0)], 0.15)
    wild, _ = probability(0.5, [Contribution("a", 10.0)], 0.60)
    assert abs(wild - 0.5) <= abs(calm - 0.5)


def test_waterfall_keeps_every_cited_contribution():
    c = Contribution("news", 3.0, ["F1"])
    _, steps = probability(0.55, [c], 0.2)
    assert steps[0] is c and steps[0].cites == ["F1"]


def test_cap_is_explained_in_the_waterfall():
    _, steps = probability(0.5, [Contribution("x", 60.0)], 0.2)
    assert any("cap" in s.label.lower() for s in steps)


def test_disagreement_bounds():
    assert disagreement([]) == 0
    assert disagreement([Contribution("a", 5), Contribution("b", 5)]) == pytest.approx(0)
    assert disagreement([Contribution("a", 5), Contribution("b", -5)]) > 0.5


@pytest.mark.parametrize("p,direction", [(0.5, "no edge"), (0.52, "no edge"), (0.56, "outperform"),
                                         (0.44, "underperform"), (0.7, "outperform")])
def test_label(p, direction):
    assert label(p)[0] == direction


def test_base_rate_is_shrunk_and_bounded(metrics):
    for m in metrics.values():
        assert 0.3 < m.values["base_rate"] < 0.7


def test_market_reaction_keys(metrics):
    r = market_reaction(metrics["HDFCBANK.NS"])
    assert set(r) == {"price_z", "volume_z", "stress_seen"}
