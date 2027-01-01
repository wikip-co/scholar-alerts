"""WAL-mode SQLite store with versioned migrations and non-destructive triage upserts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import InvalidArgumentError, StorageError
from .identity import compute_article_key
from .models import TRIAGE_STATUSES, RawMessage, SyncSummary
from .parser import parse_scholar_alert_html
from .scoring import ScoringRules

SCHEMA_VERSION = 2

_BLOB_METADATA_KEYS = frozenset({"body", "parts", "html_body", "raw", "data"})
_COMPACT_GMAIL_KEYS = ("id", "threadId", "labelIds", "internalDate", "snippet", "historyId", "sizeEstimate")

_UNPROCESSED_SIBLING_SQL = (
    "processed_at IS NULL AND NOT EXISTS ("
    "SELECT 1 FROM articles sibling "
    "WHERE sibling.paper_key = articles.paper_key AND sibling.processed_at IS NOT NULL"
    ")"
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL DEFAULT '',
    alert_name TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    sender TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    article_count INTEGER NOT NULL DEFAULT 0,
    raw_metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS papers (
    paper_key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    canonical_url TEXT NOT NULL DEFAULT '',
    doi TEXT NOT NULL DEFAULT '',
    pmid TEXT NOT NULL DEFAULT '',
    source_host TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS articles (
    article_key TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    paper_key TEXT NOT NULL,
    alert_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    source_host TEXT NOT NULL DEFAULT '',
    format_label TEXT NOT NULL DEFAULT '',
    authors_raw TEXT NOT NULL DEFAULT '',
    author_count INTEGER NOT NULL DEFAULT 0,
    publication_info TEXT NOT NULL DEFAULT '',
    pub_year INTEGER,
    snippet TEXT NOT NULL DEFAULT '',
    pdf_url TEXT NOT NULL DEFAULT '',
    doi TEXT NOT NULL DEFAULT '',
    pmid TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'review',
    status_source TEXT NOT NULL DEFAULT 'auto',
    reasons_json TEXT NOT NULL DEFAULT '[]',
    is_open_access INTEGER NOT NULL DEFAULT 0,
    received_at TEXT NOT NULL,
    processed_at TEXT,
    FOREIGN KEY (message_id) REFERENCES messages(message_id) ON DELETE CASCADE,
    FOREIGN KEY (paper_key) REFERENCES papers(paper_key)
);

CREATE INDEX IF NOT EXISTS idx_article_message_url ON articles(message_id,canonical_url);
CREATE INDEX IF NOT EXISTS idx_articles_status_score ON articles(status, score DESC, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_articles_paper_key ON articles(paper_key);
CREATE INDEX IF NOT EXISTS idx_articles_alert_name ON articles(alert_name);
CREATE INDEX IF NOT EXISTS idx_articles_source_host ON articles(source_host);
CREATE INDEX IF NOT EXISTS idx_articles_processed ON articles(processed_at);
CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers(doi) WHERE doi != '';
CREATE INDEX IF NOT EXISTS idx_papers_pmid ON papers(pmid) WHERE pmid != '';
"""


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_compact_headers(raw_headers: Any) -> list[dict[str, str]]:
    if not isinstance(raw_headers, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw_headers:
        if isinstance(item, dict) and item.get("name"):
            out.append({"name": str(item["name"]), "value": str(item.get("value") or "")})
    return out


def sanitize_raw_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Strip large Gmail MIME/HTML payload blobs while keeping compact message metadata."""
    if not isinstance(metadata, dict) or not metadata:
        return {}

    cleaned: dict[str, Any] = {}
    if isinstance(metadata.get("payload"), dict):
        payload = metadata["payload"]
        for key in _COMPACT_GMAIL_KEYS:
            if key in metadata:
                cleaned[key] = metadata[key]
        headers = _extract_compact_headers(payload.get("headers"))
        if headers:
            cleaned["headers"] = headers
        return cleaned

    for key, value in metadata.items():
        if str(key).lower() in _BLOB_METADATA_KEYS:
            continue
        if key == "headers":
            cleaned["headers"] = _extract_compact_headers(value)
        elif isinstance(value, dict):
            nested = sanitize_raw_metadata(value)
            if nested:
                cleaned[key] = nested
        else:
            cleaned[key] = value
    return cleaned


# @lat: [[lat.md/operation#From inbox to queue]]
class AlertStore:
    """Thread/process-safe WAL SQLite store for parsed Google Scholar alerts."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(str(self.db_path), timeout=30.0)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            with conn:
                yield conn

    def _init_db(self) -> None:
        with self.connect() as conn:
            current_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if current_version < SCHEMA_VERSION:
                conn.executescript(SCHEMA_SQL)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def existing_message_ids(self) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT message_id FROM messages").fetchall()
            return {str(r["message_id"]) for r in rows}

    def ingest_messages(
        self,
        messages: Iterable[RawMessage],
        *,
        rules: ScoringRules | None = None,
        skip_existing: bool = True,
    ) -> SyncSummary:
        active_rules = rules or ScoringRules.neutral()
        now = _utc_now()
        fetched = 0
        stored = 0
        skipped = 0
        parsed_total = 0
        inserted = 0
        updated = 0

        with self.connect() as conn:
            existing_msgs = (
                {
                    str(r["message_id"])
                    for r in conn.execute("SELECT message_id FROM messages").fetchall()
                }
                if skip_existing
                else set()
            )
            for msg in messages:
                fetched += 1
                if skip_existing and msg.message_id in existing_msgs:
                    skipped += 1
                    continue

                alert = parse_scholar_alert_html(msg.html_body, subject=msg.subject)
                compact_meta = json.dumps(sanitize_raw_metadata(msg.raw_metadata))
                conn.execute(
                    """
                    INSERT INTO messages (
                        message_id, thread_id, alert_name, subject, sender,
                        received_at, ingested_at, article_count, raw_metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(message_id) DO UPDATE SET
                        alert_name = excluded.alert_name,
                        subject = excluded.subject,
                        article_count = excluded.article_count,
                        raw_metadata_json = excluded.raw_metadata_json
                    """,
                    (
                        msg.message_id,
                        msg.thread_id,
                        alert.alert_name,
                        msg.subject,
                        msg.sender,
                        msg.received_at,
                        now,
                        len(alert.articles),
                        compact_meta,
                    ),
                )
                stored += 1
                existing_msgs.add(msg.message_id)

                for art in alert.articles:
                    parsed_total += 1
                    scored = active_rules.score_article(art)
                    article_key = compute_article_key(
                        msg.message_id, art.canonical_url, art.title
                    )

                    conn.execute(
                        """
                        INSERT INTO papers (
                            paper_key, title, canonical_url, doi, pmid,
                            source_host, first_seen_at, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(paper_key) DO UPDATE SET
                            title = CASE WHEN excluded.title != '' THEN excluded.title ELSE papers.title END,
                            doi = CASE WHEN excluded.doi != '' THEN excluded.doi ELSE papers.doi END,
                            pmid = CASE WHEN excluded.pmid != '' THEN excluded.pmid ELSE papers.pmid END,
                            first_seen_at = MIN(papers.first_seen_at, excluded.first_seen_at),
                            last_seen_at = MAX(papers.last_seen_at, excluded.last_seen_at)
                        """,
                        (
                            art.paper_key,
                            art.title,
                            art.canonical_url,
                            art.doi,
                            art.pmid,
                            art.source_host,
                            msg.received_at,
                            msg.received_at,
                        ),
                    )

                    # Legacy imports used different article-key hashes; also match unique
                    # (message_id, canonical_url) so --rescan updates titles in-place.
                    prior_key = conn.execute(
                        "SELECT article_key FROM articles WHERE message_id=? AND canonical_url=? AND title=?",
                        (msg.message_id, art.canonical_url, art.title),
                    ).fetchone()
                    if not prior_key:
                        url_matches = conn.execute(
                            "SELECT article_key FROM articles WHERE message_id=? AND canonical_url=?",
                            (msg.message_id, art.canonical_url),
                        ).fetchall()
                        if len(url_matches) == 1:
                            prior_key = url_matches[0]
                    if prior_key:
                        article_key = prior_key[0]
                    prior = conn.execute(
                        "SELECT status_source FROM articles WHERE article_key = ?",
                        (article_key,),
                    ).fetchone()

                    # Apply an unambiguous human decision to subsequent alerts.
                    # Inherited decisions never vote as independent human choices.
                    manual = conn.execute(
                        "SELECT DISTINCT status FROM articles WHERE paper_key=? AND status_source='manual'",
                        (art.paper_key,),
                    ).fetchall()
                    status = manual[0][0] if len(manual) == 1 else scored.status
                    source = "inherited" if len(manual) == 1 else "auto"

                    # Non-destructive upsert: preserve manual triage status on re-ingest!
                    conn.execute(
                        """
                        INSERT INTO articles (
                            article_key, message_id, paper_key, alert_name, title,
                            url, canonical_url, source_host, format_label,
                            authors_raw, author_count, publication_info, pub_year,
                            snippet, pdf_url, doi, pmid, score, status, status_source,
                            reasons_json, is_open_access, received_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(article_key) DO UPDATE SET
                            paper_key = excluded.paper_key,
                            alert_name = excluded.alert_name,
                            title = excluded.title,
                            url = excluded.url,
                            canonical_url = excluded.canonical_url,
                            source_host = excluded.source_host,
                            format_label = excluded.format_label,
                            authors_raw = excluded.authors_raw,
                            author_count = excluded.author_count,
                            publication_info = excluded.publication_info,
                            pub_year = excluded.pub_year,
                            snippet = excluded.snippet,
                            score = excluded.score,
                            reasons_json = excluded.reasons_json,
                            is_open_access = excluded.is_open_access,
                            pdf_url = CASE WHEN excluded.pdf_url != '' THEN excluded.pdf_url ELSE articles.pdf_url END,
                            doi = CASE WHEN excluded.doi != '' THEN excluded.doi ELSE articles.doi END,
                            pmid = CASE WHEN excluded.pmid != '' THEN excluded.pmid ELSE articles.pmid END,
                            status_source = CASE WHEN articles.status_source = 'manual'
                                                 THEN 'manual' ELSE excluded.status_source END,
                            status = CASE
                                WHEN articles.status_source = 'manual' THEN articles.status
                                ELSE excluded.status
                            END
                        """,
                        (
                            article_key,
                            msg.message_id,
                            art.paper_key,
                            alert.alert_name,
                            art.title,
                            art.url,
                            art.canonical_url,
                            art.source_host,
                            art.format_label,
                            art.authors_raw,
                            art.author_count,
                            art.publication_info,
                            art.pub_year,
                            art.snippet,
                            art.pdf_url,
                            art.doi,
                            art.pmid,
                            scored.score,
                            status,
                            source,
                            json.dumps(scored.reasons),
                            1 if scored.is_open_access else 0,
                            msg.received_at,
                        ),
                    )
                    if prior is None:
                        inserted += 1
                    else:
                        updated += 1

        return SyncSummary(
            messages_fetched=fetched,
            messages_stored=stored,
            messages_skipped=skipped,
            articles_parsed=parsed_total,
            articles_inserted=inserted,
            articles_updated=updated,
        )

    def list_alerts(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT alert_name,
                       COUNT(*) AS article_count,
                       SUM(CASE WHEN status = 'selected' THEN 1 ELSE 0 END) AS selected_count,
                       SUM(CASE WHEN {_UNPROCESSED_SIBLING_SQL} THEN 1 ELSE 0 END) AS unprocessed_count,
                       MAX(received_at) AS latest_received_at
                FROM articles
                GROUP BY alert_name
                ORDER BY latest_received_at DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def query_articles(
        self,
        *,
        status: str | None = None,
        alert_name: str | None = None,
        source_host: str | None = None,
        min_score: int | None = None,
        open_access_only: bool = False,
        unprocessed_only: bool = False,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if status:
            if status not in TRIAGE_STATUSES:
                raise InvalidArgumentError(f"Invalid status {status!r}")
            clauses.append("status = ?")
            params.append(status)
        if alert_name:
            clauses.append("alert_name = ?")
            params.append(alert_name)
        if source_host:
            clauses.append("(source_host = ? OR source_host LIKE ?)")
            cleaned_host = source_host.strip().lower().removeprefix("www.")
            params.extend([cleaned_host, f"%.{cleaned_host}"])
        if min_score is not None:
            clauses.append("score >= ?")
            params.append(int(min_score))
        if open_access_only:
            clauses.append("is_open_access = 1")
        if unprocessed_only:
            clauses.append(_UNPROCESSED_SIBLING_SQL)
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR snippet LIKE ? OR authors_raw LIKE ?)")
            params.extend([like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM articles
            {where_sql}
            ORDER BY score DESC, received_at DESC
            LIMIT ? OFFSET ?
        """
        params.extend([max(1, int(limit)), max(0, int(offset))])

        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            results: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                item["reasons"] = json.loads(item.pop("reasons_json", "[]"))
                item["is_open_access"] = bool(item["is_open_access"])
                results.append(item)
            return results

    def set_triage_status(self, article_keys: Iterable[str], status: str) -> int:
        if status not in TRIAGE_STATUSES:
            allowed = ", ".join(sorted(TRIAGE_STATUSES))
            raise InvalidArgumentError(f"Invalid status {status!r}; expected one of: {allowed}")
        keys = [k.strip() for k in article_keys if k and k.strip()]
        if not keys:
            return 0
        placeholders = ",".join("?" for _ in keys)
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE articles SET status = ?, status_source = 'manual' WHERE article_key IN ({placeholders})",
                [status, *keys],
            )
            return cur.rowcount

    def mark_processed(
        self,
        *,
        article_key: str | None = None,
        paper_key: str | None = None,
    ) -> int:
        if not article_key and not paper_key:
            raise InvalidArgumentError("Provide article_key or paper_key")
        now = _utc_now()
        with self.connect() as conn:
            resolved_paper_key = paper_key
            if not resolved_paper_key and article_key:
                row = conn.execute(
                    "SELECT paper_key FROM articles WHERE article_key = ?",
                    (article_key,),
                ).fetchone()
                if row:
                    resolved_paper_key = str(row["paper_key"])
            if resolved_paper_key:
                # Consistently mark all duplicate alert rows sharing the same canonical paper
                cur = conn.execute(
                    "UPDATE articles SET processed_at = COALESCE(processed_at, ?) WHERE paper_key = ?",
                    (now, resolved_paper_key),
                )
                return cur.rowcount
            cur = conn.execute(
                "UPDATE articles SET processed_at = COALESCE(processed_at, ?) WHERE article_key = ?",
                (now, article_key),
            )
            return cur.rowcount

    def stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            msg_count = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            art_count = int(conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0])
            paper_count = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
            unprocessed = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM articles WHERE {_UNPROCESSED_SIBLING_SQL}"
                ).fetchone()[0]
            )
            by_status = {
                str(r["status"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM articles GROUP BY status"
                ).fetchall()
            }
            journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
            return {
                "db_path": str(self.db_path),
                "schema_version": SCHEMA_VERSION,
                "journal_mode": journal_mode,
                "messages": msg_count,
                "articles": art_count,
                "unique_papers": paper_count,
                "unprocessed_articles": unprocessed,
                "by_status": by_status,
            }

    def backup_to(self, destination: str | Path) -> dict[str, Any]:
        """Perform a safe online SQLite backup with integrity verification."""
        dest = Path(destination).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with (
            self.connect() as src_conn,
            closing(sqlite3.connect(str(dest))) as dst_conn,
            dst_conn,
        ):
            src_conn.backup(dst_conn)
            integrity = str(dst_conn.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.lower() != "ok":
            raise StorageError(f"Backup integrity check failed: {integrity}")
        return {
            "source_db": str(self.db_path),
            "backup_path": str(dest),
            "bytes": dest.stat().st_size,
            "integrity": integrity,
        }
