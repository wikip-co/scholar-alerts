"""Pure Google Scholar alert HTML parser (decoupled from scoring/storage)."""

from __future__ import annotations

import html as html_lib
import re
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup, Tag

from .identity import (
    canonicalize_url,
    compute_paper_key,
    extract_host,
    extract_pmid,
    normalize_doi,
)
from .models import ParsedAlert, ParsedArticle

_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_FORMAT_LABEL_RE = re.compile(r"^\[([A-Z]{2,8})\]$")


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return html_lib.unescape(" ".join(value.split())).strip()


def unwrap_scholar_url(url: str) -> str:
    """Unwrap Google Scholar scholar_url redirect links."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if "scholar.google." in host and parsed.path.rstrip("/").endswith("/scholar_url"):
        qs = parse_qs(parsed.query)
        target = (qs.get("url") or qs.get("q") or [""])[0]
        if target:
            return unquote(target).strip()
    return raw


def count_authors(authors_segment: str) -> int:
    cleaned = _clean_text(authors_segment)
    if not cleaned:
        return 0
    # Strip trailing ellipsis ("...") or "et al."
    has_more = cleaned.endswith(("...", "…")) or "et al" in cleaned.lower()
    stripped = re.sub(r"(?:,?\s*(?:\.\.\.|…|et\s+al\.?))$", "", cleaned, flags=re.IGNORECASE).strip()
    if not stripped:
        return 1 if has_more else 0
    parts = [p.strip() for p in re.split(r",|\band\b", stripped) if p.strip()]
    return len(parts) + (1 if has_more else 0)


def _extract_alert_name(soup: BeautifulSoup, subject: str) -> str:
    # 1. Footer anchor like [Resveratrol] linking to scholar.google.com/scholar?q=...
    for link in soup.find_all("a", href=True):
        href = str(link["href"])
        if "scholar.google." in href and "scholar?" in href:
            text = _clean_text(link.get_text(" ", strip=True))
            if text.startswith("[") and text.endswith("]") and len(text) > 2:
                return text[1:-1].strip()
    # 2. Subject / <title> fallback: "Resveratrol - new results" -> "Resveratrol"
    for candidate in (subject, soup.title.get_text(" ", strip=True) if soup.title else ""):
        cleaned = _clean_text(candidate)
        if not cleaned:
            continue
        cleaned = re.sub(r"\s*[-–—]\s*new\s+(?:results|articles|citations)\s*$", "", cleaned, flags=re.IGNORECASE)
        if cleaned:
            return cleaned
    return "Scholar Alert"


def _split_authors_and_pub(line: str) -> tuple[str, str, int | None]:
    cleaned = _clean_text(line)
    if not cleaned:
        return "", "", None
    if " - " in cleaned:
        authors_part, pub_part = cleaned.split(" - ", 1)
    else:
        authors_part, pub_part = cleaned, ""
    year_match = _YEAR_RE.search(pub_part or cleaned)
    pub_year = int(year_match.group(1)) if year_match else None
    return authors_part.strip(), pub_part.strip(), pub_year


def parse_scholar_alert_html(raw_html: str, *, subject: str = "") -> ParsedAlert:
    """Parse a Google Scholar alert email HTML document into a ParsedAlert."""
    soup = BeautifulSoup(raw_html or "", "html.parser")
    alert_name = _extract_alert_name(soup, subject)
    articles: list[ParsedArticle] = []

    for heading in soup.find_all("h3"):
        title_link = heading.find("a", class_="gse_alrt_title") or heading.find("a", href=True)
        if not isinstance(title_link, Tag):
            continue

        title = _clean_text(title_link.get_text(" ", strip=True))
        raw_href = str(title_link.get("href") or "").strip()
        if not title or not raw_href:
            continue

        url = unwrap_scholar_url(raw_href)
        canonical_url = canonicalize_url(url)
        source_host = extract_host(url)

        # Format label like [HTML], [PDF], [BOOK] inside <h3><span>
        format_label = ""
        for span in heading.find_all("span"):
            span_text = _clean_text(span.get_text(" ", strip=True))
            fmt_match = _FORMAT_LABEL_RE.match(span_text)
            if fmt_match:
                format_label = fmt_match.group(1)
                break

        # Collect sibling blocks until the next <h3> or footer separator
        sibling_divs: list[Tag] = []
        pdf_url = ""
        for sib in heading.find_next_siblings():
            if not isinstance(sib, Tag):
                continue
            if sib.name == "h3":
                break
            if sib.name == "div":
                text = _clean_text(sib.get_text(" ", strip=True))
                # Check for explicit PDF link inside sibling block
                for a in sib.find_all("a", href=True):
                    href_u = unwrap_scholar_url(str(a["href"]))
                    link_text = _clean_text(a.get_text(" ", strip=True)).lower()
                    if not pdf_url and (
                        href_u.lower().endswith(".pdf") or "[pdf]" in link_text or link_text == "pdf"
                    ):
                        pdf_url = href_u
                if text:
                    sibling_divs.append(sib)
            if len(sibling_divs) >= 3:
                break

        authors_raw = ""
        pub_info = ""
        pub_year: int | None = None
        snippet = ""

        if sibling_divs:
            authors_raw, pub_info, pub_year = _split_authors_and_pub(
                sibling_divs[0].get_text(" ", strip=True)
            )
        if len(sibling_divs) >= 2:
            snippet = _clean_text(sibling_divs[1].get_text(" ", strip=True))

        if not pdf_url and (format_label == "PDF" or url.lower().endswith(".pdf")):
            pdf_url = url

        doi = normalize_doi(url) or normalize_doi(snippet)
        pmid = extract_pmid(url)
        paper_key = compute_paper_key(
            doi=doi,
            pmid=pmid,
            canonical_url=canonical_url,
            title=title,
        )

        articles.append(
            ParsedArticle(
                title=title,
                url=url,
                canonical_url=canonical_url,
                source_host=source_host,
                format_label=format_label,
                authors_raw=authors_raw,
                author_count=count_authors(authors_raw),
                publication_info=pub_info,
                pub_year=pub_year,
                snippet=snippet,
                pdf_url=pdf_url,
                doi=doi,
                pmid=pmid,
                paper_key=paper_key,
            )
        )

    return ParsedAlert(alert_name=alert_name, articles=articles)
