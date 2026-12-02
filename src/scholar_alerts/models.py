from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

TRIAGE_STATUSES = frozenset({"review", "selected", "rejected", "invalid"})


@dataclass(frozen=True, slots=True)
class RawMessage:
    message_id: str
    subject: str
    sender: str
    received_at: str
    html_body: str
    thread_id: str = ""
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ParsedArticle:
    title: str
    url: str
    canonical_url: str
    source_host: str
    format_label: str = ""
    authors_raw: str = ""
    author_count: int = 0
    publication_info: str = ""
    pub_year: int | None = None
    snippet: str = ""
    pdf_url: str = ""
    doi: str = ""
    pmid: str = ""
    paper_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ParsedAlert:
    alert_name: str
    articles: list[ParsedArticle] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "alert_name": self.alert_name,
            "count": len(self.articles),
            "articles": [a.to_dict() for a in self.articles],
        }


@dataclass(frozen=True, slots=True)
class ScoreResult:
    score: int
    status: str
    is_open_access: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class SyncSummary:
    messages_fetched: int
    messages_stored: int
    messages_skipped: int
    articles_parsed: int
    articles_inserted: int
    articles_updated: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
