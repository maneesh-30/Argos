"""Tamil/Telugu explanations, the icon array, 'what would change this view' and the dissent score."""

import pytest

from argos.explain import (
    DISSENT_MAX,
    FILLED_DOT,
    HOLLOW_DOT,
    LABEL_AGREE,
    LABEL_MIXED,
    LABEL_NO_POINTS,
    LABEL_SPLIT,
    dissent_label,
    dissent_score,
    hindi_mode,
    icon_array,
    icon_array_text,
    spoken,
    tamil_mode,
    telugu_mode,
    what_would_change,
)
from argos.models import Argument, Contribution, Forecast
from argos.ui.display import LARGE_TEXT_CSS

TAMIL_BLOCK = ("஀", "௿")
TELUGU_BLOCK = ("ఀ", "౿")


def _forecast(p=0.62, invalidation=None, contributions=None):
    return Forecast(
        ticker="HDFCBANK.NS",
        name="HDFC Bank",
        horizon_days=20,
        probability=p,
        base_rate=0.5,
        contributions=contributions
        if contributions is not None
        else [
            Contribution("3-month momentum vs Nifty", 6.0, ["M:rel_60d"]),
            Contribution("Negative company news (1 fact)", -2.0, ["F1"]),
            Contribution("Interest-rate cut vs Banks sector sensitivity", 3.0, ["F2"]),
            Contribution("Humility adjustment (uncertainty)", -1.0, ["M:vol_ann"]),
        ],
        direction="outperform" if p > 0.53 else "no edge",
        confidence_label="moderate",
        thesis="",
        premortem=[],
        invalidation=invalidation
        if invalidation is not None
        else ["Thesis is wrong if the price closes below ₹1,550 (a 1.5-sigma 4-week fall from ₹1,700)."],
        disagreement=0.2,
    )


def _in_block(text, block):
    return sum(1 for ch in text if block[0] <= ch <= block[1])


def _arg(agent, n_points, cites=1):
    return Argument(
        agent, "x", [{"text": "t", "cites": [f"F{i}" for i in range(cites)]} for _ in range(n_points)]
    )


@pytest.mark.parametrize(("fn", "block"), [(tamil_mode, TAMIL_BLOCK), (telugu_mode, TELUGU_BLOCK)])
def test_regional_text_is_in_the_right_script_with_digits(fn, block):
    text = fn(_forecast(0.62), 2)
    assert _in_block(text, block) > 50
    assert "62%" in text and "2" in text and "HDFC Bank" in text
    assert "SEBI" in text  # the disclaimer is always there


@pytest.mark.parametrize("fn", [tamil_mode, telugu_mode])
def test_regional_text_has_no_devanagari(fn):
    assert not any("ऀ" <= ch <= "ॿ" for ch in fn(_forecast(), 0))


@pytest.mark.parametrize("fn", [tamil_mode, telugu_mode])
def test_regional_text_mentions_kept_out_only_when_some(fn):
    assert len(fn(_forecast(), 3).split("\n\n")) == len(fn(_forecast(), 0).split("\n\n")) + 1


@pytest.mark.parametrize("fn", [tamil_mode, telugu_mode])
def test_regional_views_differ_by_band(fn):
    assert fn(_forecast(0.70), 0) != fn(_forecast(0.50), 0).replace("50%", "70%")


def test_regional_hits_out_of_ten_match_probability():
    text = telugu_mode(_forecast(0.70), 0)
    assert "సుమారు 7 " in text and "3 కాకపోవచ్చు" in text


def test_hindi_mode_unchanged_structure():
    assert "**एक लाइन में:**" in hindi_mode(_forecast(), 0)


def test_spoken_strips_bold_markers():
    assert "**" not in spoken(tamil_mode(_forecast(), 1))


@pytest.mark.parametrize(("p", "filled"), [(0.2, 2), (0.5, 5), (0.62, 6), (0.66, 7), (0.8, 8)])
def test_icon_array_counts(p, filled):
    dots = icon_array(p)
    assert len(dots) == 10
    assert dots.count(FILLED_DOT) == filled and dots.count(HOLLOW_DOT) == 10 - filled
    assert dots == FILLED_DOT * filled + HOLLOW_DOT * (10 - filled)  # filled first, then hollow


def test_icon_array_text_spells_it_out():
    text = icon_array_text(0.62)
    assert text.startswith("About 6 in 10") and "4 hollow" in text


def test_what_would_change_cites_invalidation_levels():
    f = _forecast()
    lines = what_would_change(f)
    assert lines and f.invalidation[0] in lines[0] and "₹1,550" in lines[0]


def test_what_would_change_names_biggest_factors_not_adjustments():
    joined = "\n".join(what_would_change(_forecast()))
    assert "3-month momentum vs Nifty" in joined and "Interest-rate cut" in joined
    assert "Humility adjustment" not in joined


def test_what_would_change_flip_stays_inside_the_cap():
    f = _forecast(0.78, contributions=[Contribution("Positive company news (3 facts)", 20.0, ["F1"])])
    flip = next(line for line in what_would_change(f) if "Positive company news" in line)
    assert "about 58%" in flip and "about 38%" in flip


def test_what_would_change_without_rate_facts_mentions_repo_rate():
    f = _forecast(contributions=[Contribution("3-month momentum vs Nifty", 4.0, ["M:rel_60d"])])
    assert any("repo-rate" in line for line in what_would_change(f))


def test_what_would_change_no_edge_call():
    lines = what_would_change(_forecast(0.51, contributions=[]))
    assert any("already a 'no edge' call" in line for line in lines)


def test_dissent_bounds_and_labels():
    assert dissent_score([]).label == LABEL_NO_POINTS and dissent_score([]).score == 0
    one_sided = dissent_score([_arg("Bull", 3), _arg("Bear", 0)])
    assert one_sided.score == 0 and one_sided.label == LABEL_AGREE
    even = dissent_score([_arg("Bull", 2), _arg("Bear (rebuttal)", 2)])
    assert even.score == DISSENT_MAX and even.label == LABEL_SPLIT
    mixed = dissent_score([_arg("Bull", 3), _arg("Bear", 1)])
    assert 0 < mixed.score < DISSENT_MAX and mixed.label == LABEL_MIXED


def test_dissent_ignores_sceptic_and_caps_citations():
    d = dissent_score([_arg("Bull", 1, cites=10), _arg("Sceptic", 5), _arg("Bear", 1)])
    assert d.bull == 3 and d.bear == 1


@pytest.mark.parametrize(
    ("score", "label"), [(0, LABEL_AGREE), (33, LABEL_AGREE), (34, LABEL_MIXED), (67, LABEL_SPLIT)]
)
def test_dissent_label_edges(score, label):
    assert dissent_label(score) == label


def test_dissent_on_a_real_run(desk_run):
    d = dissent_score(desk_run.reports["HDFCBANK.NS"].arguments)
    assert 0 <= d.score <= DISSENT_MAX and d.bull + d.bear > 0


def test_what_would_change_on_a_real_run(desk_run):
    f = desk_run.reports["HDFCBANK.NS"].forecast
    lines = what_would_change(f)
    assert all(level in "\n".join(lines) for level in f.invalidation)


def test_large_text_css_is_a_fixed_style_block():
    assert LARGE_TEXT_CSS.startswith("<style>") and LARGE_TEXT_CSS.rstrip().endswith("</style>")
    assert "<script" not in LARGE_TEXT_CSS
