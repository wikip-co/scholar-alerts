from __future__ import annotations

from pathlib import Path

from scholar_alerts.models import ParsedArticle
from scholar_alerts.scoring import ScoringRules

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_neutral_rules_are_domain_agnostic() -> None:
    rules = ScoringRules.neutral()
    art = ParsedArticle(
        title="Broiler poultry randomized controlled trial",
        url="https://mdpi.com/1",
        canonical_url="https://mdpi.com/1",
        source_host="mdpi.com",
        author_count=5,
    )
    res = rules.score_article(art)
    assert res.score == 0
    assert res.status == "review"
    assert res.is_open_access is False
    assert res.reasons == []


def test_biomedical_rules_word_boundary_no_false_substring_match() -> None:
    rules = ScoringRules.from_file(EXAMPLES / "biomedical_rules.json")

    # "feedback" and "microprocessor" must NOT trigger "feed" or "crop"
    clean_art = ParsedArticle(
        title="Neuroprotective feedback loops in human adults",
        url="https://www.mdpi.com/123",
        canonical_url="https://mdpi.com/123",
        source_host="mdpi.com",
        author_count=4,
        snippet="A randomized controlled trial using microprocessor monitoring in patients.",
    )
    res = rules.score_article(clean_art)
    assert res.status == "selected"
    assert res.score >= 10
    assert res.is_open_access is True
    assert not any("crop" in r for r in res.reasons)

    # Actual livestock/poultry study gets rejected
    ag_art = ParsedArticle(
        title="Broiler growth using herbal feed additive in poultry",
        url="https://ag.example.org/1",
        canonical_url="https://ag.example.org/1",
        source_host="ag.example.org",
        author_count=1,
        snippet="Evaluated chickens on crop diets.",
    )
    res_ag = rules.score_article(ag_art)
    assert res_ag.status == "rejected"
    assert res_ag.score <= -10
    assert res_ag.is_open_access is False
