from __future__ import annotations

from scholar_alerts.identity import (
    canonicalize_url,
    compute_paper_key,
    extract_host,
    extract_pmid,
    normalize_doi,
)


def test_canonicalize_url_strips_tracking_preserves_identity_params() -> None:
    u1 = canonicalize_url("http://www.example.org/article?id=101&utm_source=scholar&fbclid=abc")
    u2 = canonicalize_url("https://example.org/article?id=102&utm_medium=email")
    u1_again = canonicalize_url("https://example.org/article/?id=101")

    assert u1 == "https://example.org/article?id=101"
    assert u2 == "https://example.org/article?id=102"
    assert u1 == u1_again
    assert u1 != u2


def test_paper_key_priority_and_empty_ids() -> None:
    k_doi = compute_paper_key(doi="https://doi.org/10.1000/XYZ", pmid="12345", canonical_url="https://a.org/1", title="A")
    k_doi_same = compute_paper_key(doi="10.1000/xyz", canonical_url="https://b.org/2", title="B")
    assert k_doi == k_doi_same

    k_url1 = compute_paper_key(doi="", pmid="", canonical_url="https://a.org/p?id=1", title="T")
    k_url2 = compute_paper_key(doi="", pmid="", canonical_url="https://a.org/p?id=2", title="T")
    assert k_url1 != k_url2


def test_normalize_helpers() -> None:
    assert normalize_doi("doi: 10.1038/s41598-024-00001-1.") == "10.1038/s41598-024-00001-1"
    assert extract_pmid("https://pubmed.ncbi.nlm.nih.gov/38912345/") == "38912345"
    assert extract_host("https://www.FrontiersIn.org/articles/123") == "frontiersin.org"


def test_oup_advance_article_page_id_is_not_part_of_doi() -> None:
    doi = "10.1093/ced/llaf388"
    raw = f"{doi}/8238406"
    for kind in ("advance-article", "advance-article-abstract"):
        assert normalize_doi(f"https://academic.oup.com/ced/{kind}/doi/{raw}?x=y") == doi
    assert normalize_doi(f"https://academic.oup.com/ced/advance-article-pdf/doi/{raw}/llaf388.pdf") == doi
    assert normalize_doi(raw) == raw
    assert normalize_doi(f"https://doi.org/{raw}") == raw
    assert normalize_doi("10.21203/rs.3.rs-6415061/v1") == "10.21203/rs.3.rs-6415061/v1"


def test_normalize_doi_strips_publisher_suffixes_and_preserves_balanced_parens() -> None:
    # Frontiers /full vs /abstract vs /pdf vs /html
    expected = "10.3389/fnut.2026.99999"
    for url in (
        "https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/full",
        "https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/abstract",
        "https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/pdf",
        "https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/html/",
        "https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/full?utm_source=scholar",
        "10.3389/fnut.2026.99999.full",
        "10.3389/fnut.2026.99999.pdf",
        "10.3389/fnut.2026.99999/full.pdf",
    ):
        assert normalize_doi(url) == expected, f"Failed for {url}"

    assert compute_paper_key(
        doi="https://www.frontiersin.org/articles/10.3389/fnut.2026.99999/full"
    ) == compute_paper_key(
        doi="https://www.frontiersin.org/articles/10.3389/fnut.2026.99999/abstract"
    )

    # Springer .pdf and Wiley /epdf
    assert normalize_doi("https://link.springer.com/content/pdf/10.1007/s00394-025-01234-5.pdf") == "10.1007/s00394-025-01234-5"
    assert normalize_doi("https://onlinelibrary.wiley.com/doi/10.1002/ptr.8123/epdf") == "10.1002/ptr.8123"
    assert normalize_doi("https://onlinelibrary.wiley.com/doi/epdf/10.1002/ptr.8123") == "10.1002/ptr.8123"
    assert normalize_doi("http://dx.doi.org/10.1038/s41598-024-00001-1") == "10.1038/s41598-024-00001-1"

    # Balanced parentheses preserved, trailing sentence punctuation / unbalanced parens stripped
    assert normalize_doi("10.1016/S0378-8741(02)00147-2") == "10.1016/S0378-8741(02)00147-2"
    assert normalize_doi("(see 10.1016/S0378-8741(02)00147-2).") == "10.1016/S0378-8741(02)00147-2"
    assert normalize_doi("10.1002/abc(123)") == "10.1002/abc(123)"
    assert normalize_doi("(10.1002/abc(123)).") == "10.1002/abc(123)"
    assert normalize_doi("(10.1038/s41598-024-00001-1).") == "10.1038/s41598-024-00001-1"
