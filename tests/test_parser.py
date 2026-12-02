from __future__ import annotations

from pathlib import Path

from scholar_alerts.parser import count_authors, parse_scholar_alert_html, unwrap_scholar_url

FIXTURES = Path(__file__).parent / "fixtures"


def test_unwrap_scholar_redirect_and_passthrough() -> None:
    wrapped = "https://scholar.google.com/scholar_url?url=https%3A%2F%2Fexample.org%2Fpaper%3Fid%3D7&hl=en"
    assert unwrap_scholar_url(wrapped) == "https://example.org/paper?id=7"
    assert unwrap_scholar_url("https://example.org/direct") == "https://example.org/direct"


def test_count_authors_handles_and_and_ellipsis() -> None:
    assert count_authors("Jane Doe") == 1
    assert count_authors("Jane Doe, John Roe and Jill Poe") == 3
    assert count_authors("A. One, B. Two, C. Three…") == 4
    assert count_authors("") == 0


def test_parse_scholar_alert_fixture() -> None:
    html = (FIXTURES / "scholar_alert_basic.html").read_text(encoding="utf-8")
    alert = parse_scholar_alert_html(html)

    assert alert.alert_name == "Resveratrol"
    assert len(alert.articles) == 2

    first, second = alert.articles
    assert first.format_label == "HTML"
    assert first.title == "Resveratrol improves vascular function in adults"
    assert first.canonical_url == "https://mdpi.com/2072-6643/18/1/100"
    assert first.source_host == "mdpi.com"
    assert first.author_count == 4
    assert first.pub_year == 2026

    assert second.format_label == "PDF"
    assert second.canonical_url == "https://ag.example.org/article?id=99"
    assert second.author_count == 1
    assert second.pdf_url.startswith("https://ag.example.org/article")
