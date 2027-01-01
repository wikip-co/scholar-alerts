"""Query-safe URL canonicalization and canonical paper identity."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
_DOI_SUFFIX_RE = re.compile(
    r"(?:/(?:full|abstract|pdf|epdf|html)|\.(?:pdf|full))+$",
    re.IGNORECASE,
)
PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{5,9})(?:/|$)", re.IGNORECASE)

# Only strip analytics/tracking query parameters; preserve identity params like ?id=123 or ?article=456
TRACKING_PARAM_EXACT = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "yclid",
        "ref",
        "ref_src",
        "source",
        "via",
        "s",
        "_ga",
        "_gl",
    }
)
TRACKING_PARAM_PREFIXES = ("utm_", "ga_", "pk_", "oly_", "vero_", "hs")


def _trim_doi(doi: str) -> str:
    """Strip trailing publisher format/path suffixes and unbalanced punctuation."""
    current = doi
    while True:
        prev = current
        current = current.rstrip(".,;]}:/")
        while current.endswith(")") and current.count(")") > current.count("("):
            current = current[:-1]
        current = _DOI_SUFFIX_RE.sub("", current)
        current = current.rstrip(".,;]}:/")
        if current == prev:
            return current


def normalize_doi(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = unquote(raw.strip())
    cleaned = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^doi:\s*", "", cleaned, flags=re.IGNORECASE)
    # OUP appends a numeric page ID after the DOI on article and PDF URLs.
    # Numeric components can be legitimate in bare DOIs and on other hosts.
    if re.match(r"^https?://academic\.oup\.com/", cleaned, re.IGNORECASE):
        path = urlsplit(cleaned).path
        oup = re.search(
            r"/(?:advance-)?article(?:-abstract|-pdf)?/doi/(10\.1093/[^/]+/[^/]+)/[0-9]+(?:/[^/]+\.pdf)?/?$",
            path,
            re.IGNORECASE,
        )
        if oup:
            cleaned = oup.group(1)
    match = DOI_RE.search(cleaned)
    return _trim_doi(match.group(1)) if match else ""


def extract_pmid(url: str | None) -> str:
    if not url:
        return ""
    match = PMID_URL_RE.search(url)
    return match.group(1) if match else ""


def canonicalize_url(url: str) -> str:
    """Normalize host/scheme/path while stripping only tracking query parameters."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if not parsed.hostname:
        return raw

    host = parsed.hostname.lower()
    if host.startswith("www."):
        host = host[4:]

    port_suffix = ""
    if parsed.port and not (
        (parsed.scheme == "http" and parsed.port == 80)
        or (parsed.scheme == "https" and parsed.port == 443)
    ):
        port_suffix = f":{parsed.port}"

    path = re.sub(r"/{2,}", "/", parsed.path or "/").rstrip("/") or "/"

    kept_params = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=False):
        kl = k.lower()
        if kl in TRACKING_PARAM_EXACT or kl.startswith(TRACKING_PARAM_PREFIXES):
            continue
        kept_params.append((k, v))
    kept_params.sort()
    query = urlencode(kept_params)

    return urlunsplit(("https", f"{host}{port_suffix}", path, query, ""))


def extract_host(url: str) -> str:
    host = (urlsplit(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def compute_paper_key(
    *,
    doi: str = "",
    pmid: str = "",
    canonical_url: str = "",
    title: str = "",
) -> str:
    """Compute a stable SHA-256 identity key prioritizing DOI > PMID > canonical URL > title."""
    norm_doi = normalize_doi(doi).lower()
    if norm_doi:
        basis = f"doi:{norm_doi}"
    elif pmid.strip():
        basis = f"pmid:{pmid.strip()}"
    elif canonical_url.strip():
        basis = f"url:{canonical_url.strip().lower()}"
    else:
        basis = f"title:{normalize_title_key(title)}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def compute_article_key(message_id: str, canonical_url: str, title: str) -> str:
    basis = f"{message_id}|{canonical_url.lower()}|{normalize_title_key(title)}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]
