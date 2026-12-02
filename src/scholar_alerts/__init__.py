from __future__ import annotations

from .cli import main
from .config import DEFAULT_GMAIL_QUERY, AlertsConfig
from .errors import (
    ConfigurationError,
    InvalidArgumentError,
    ScholarAlertsError,
    StorageError,
    TransportError,
)
from .identity import (
    canonicalize_url,
    compute_article_key,
    compute_paper_key,
    extract_host,
    extract_pmid,
    normalize_doi,
)
from .models import (
    TRIAGE_STATUSES,
    ParsedAlert,
    ParsedArticle,
    RawMessage,
    ScoreResult,
    SyncSummary,
)
from .parser import count_authors, parse_scholar_alert_html, unwrap_scholar_url
from .scoring import ScoringRules, TermRule
from .store import AlertStore
from .transport import MessageSource
from .transport.eml import EmlMessageSource
from .transport.gws import (
    GwsGmailSource,
    decode_base64url,
    extract_html_from_gmail_payload,
)

__all__ = [
    "AlertStore",
    "AlertsConfig",
    "ConfigurationError",
    "DEFAULT_GMAIL_QUERY",
    "EmlMessageSource",
    "GwsGmailSource",
    "InvalidArgumentError",
    "MessageSource",
    "ParsedAlert",
    "ParsedArticle",
    "RawMessage",
    "ScholarAlertsError",
    "ScoreResult",
    "ScoringRules",
    "StorageError",
    "SyncSummary",
    "TRIAGE_STATUSES",
    "TermRule",
    "TransportError",
    "canonicalize_url",
    "compute_article_key",
    "compute_paper_key",
    "count_authors",
    "decode_base64url",
    "extract_host",
    "extract_html_from_gmail_payload",
    "extract_pmid",
    "main",
    "normalize_doi",
    "parse_scholar_alert_html",
    "unwrap_scholar_url",
]
