from __future__ import annotations

from pathlib import Path

from scholar_alerts.models import RawMessage
from scholar_alerts.scoring import ScoringRules
from scholar_alerts.store import AlertStore

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_wal_store_ingest_preserves_manual_triage_and_marks_siblings(tmp_path: Path) -> None:
    db_path = tmp_path / "alerts.db"
    store = AlertStore(db_path)
    rules = ScoringRules.from_file(EXAMPLES / "biomedical_rules.json")
    html = (FIXTURES / "scholar_alert_basic.html").read_text(encoding="utf-8")

    msg1 = RawMessage(
        message_id="msg-1",
        subject="Resveratrol - new results",
        sender="scholaralerts-noreply@google.com",
        received_at="2026-12-01T10:00:00Z",
        html_body=html,
    )
    summary = store.ingest_messages([msg1], rules=rules)
    assert summary.messages_stored == 1
    assert summary.articles_inserted == 2

    stats = store.stats()
    assert stats["journal_mode"].lower() == "wal"
    assert stats["unique_papers"] == 2

    selected = store.query_articles(status="selected", open_access_only=True)
    assert len(selected) == 1
    key = selected[0]["article_key"]

    # Manually triage the article to "invalid"
    assert store.set_triage_status([key], "invalid") == 1

    # Re-ingest the exact same message (skip_existing=False): manual triage MUST survive!
    rescan = store.ingest_messages([msg1], rules=rules, skip_existing=False)
    assert rescan.articles_updated == 2
    after = store.query_articles(status="invalid")
    assert len(after) == 1
    assert after[0]["article_key"] == key

    # Ingest a second message containing the same paper -> mark_processed updates both sibling rows
    msg2 = RawMessage(
        message_id="msg-2",
        subject="Resveratrol - new results",
        sender="scholaralerts-noreply@google.com",
        received_at="2026-12-01T12:00:00Z",
        html_body=html,
    )
    store.ingest_messages([msg2], rules=rules)
    assert len(store.query_articles(status="invalid")) == 2
    assert not store.query_articles(status="selected", open_access_only=True)
    updated_count = store.mark_processed(article_key=key)
    assert updated_count == 2

    # Online backup succeeds and passes integrity_check
    backup = store.backup_to(tmp_path / "backup.db")
    assert backup["integrity"] == "ok"
    assert Path(backup["backup_path"]).is_file()


def test_oup_repair_requires_backup_and_preserves_decisions(tmp_path):
    from scholar_alerts.identity import compute_paper_key
    from scholar_alerts.repair import repair_oup
    store = AlertStore(tmp_path / "alerts.db")
    html = (FIXTURES / "scholar_alert_basic.html").read_text()
    store.ingest_messages([RawMessage(message_id="1", subject="Resveratrol - new results",
                          sender="scholaralerts-noreply@google.com", received_at="2026-12-01T12:00:00Z",
                          html_body=html)], rules=ScoringRules.from_file(EXAMPLES / "biomedical_rules.json"))
    row = store.query_articles()[0]
    store.set_triage_status([row["article_key"]], "invalid")
    doi = "10.1093/ced/llaf388"
    with store.connect() as db:
        db.execute("UPDATE papers SET doi=? WHERE paper_key=?", (doi+"/8238406", row["paper_key"]))
        db.execute("UPDATE articles SET doi=?,source_host='academic.oup.com',url=? WHERE article_key=?",
                   (doi+"/8238406", "https://academic.oup.com/ced/advance-article/doi/"+doi+"/8238406", row["article_key"]))
    assert repair_oup(store)["eligible_rows"] == 1
    assert store.query_articles(status="invalid")[0]["doi"].endswith("/8238406")
    assert repair_oup(store, tmp_path / "old.db")["eligible_rows"] == 1
    assert store.query_articles(status="invalid")[0]["paper_key"] == compute_paper_key(doi=doi)
    assert repair_oup(store)["eligible_rows"] == 0


def test_duplicate_emls_full_vs_abstract_dedupe_and_preserve_rejected_triage(tmp_path: Path) -> None:
    from scholar_alerts.transport.eml import EmlMessageSource

    eml_full = tmp_path / "alert_full.eml"
    eml_abstract = tmp_path / "alert_abstract.eml"
    eml_full.write_text(
        "Message-ID: <frontiers-full-1@google.com>\n"
        "Subject: Nutrition - new results\n"
        "From: scholaralerts-noreply@google.com\n"
        "Date: Tue, 01 Dec 2026 10:00:00 +0000\n"
        "Content-Type: text/html; charset=utf-8\n\n"
        '<html><body><h3><a class="gse_alrt_title" '
        'href="https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/full">'
        "Curcumin randomized trial in adults</a></h3>"
        "<div>A Smith, B Jones - Frontiers in Nutrition, 2026</div>"
        "<div>Randomized clinical trial evaluating curcumin.</div></body></html>",
        encoding="utf-8",
    )
    eml_abstract.write_text(
        "Message-ID: <frontiers-abs-2@google.com>\n"
        "Subject: Nutrition - new results\n"
        "From: scholaralerts-noreply@google.com\n"
        "Date: Wed, 02 Dec 2026 10:00:00 +0000\n"
        "Content-Type: text/html; charset=utf-8\n\n"
        '<html><body><h3><a class="gse_alrt_title" '
        'href="https://www.frontiersin.org/journals/nutrition/articles/10.3389/fnut.2026.99999/abstract">'
        "Curcumin randomized trial in adults</a></h3>"
        "<div>A Smith, B Jones - Frontiers in Nutrition, 2026</div>"
        "<div>Randomized clinical trial evaluating curcumin.</div></body></html>",
        encoding="utf-8",
    )

    store = AlertStore(tmp_path / "alerts.db")
    rules = ScoringRules.from_file(EXAMPLES / "biomedical_rules.json")

    store.ingest_messages(EmlMessageSource(eml_full).iter_messages(), rules=rules)
    first_rows = store.query_articles()
    assert len(first_rows) == 1
    assert first_rows[0]["doi"] == "10.3389/fnut.2026.99999"
    store.set_triage_status([first_rows[0]["article_key"]], "rejected")

    store.ingest_messages(EmlMessageSource(eml_abstract).iter_messages(), rules=rules)
    all_rows = store.query_articles()
    assert len(all_rows) == 2
    assert {r["doi"] for r in all_rows} == {"10.3389/fnut.2026.99999"}
    assert len({r["paper_key"] for r in all_rows}) == 1
    assert all(r["status"] == "rejected" for r in all_rows)
    assert store.stats()["unique_papers"] == 1


def test_sibling_processed_consistency_across_query_stats_and_alerts(tmp_path: Path) -> None:
    store = AlertStore(tmp_path / "alerts.db")
    html = (FIXTURES / "scholar_alert_basic.html").read_text(encoding="utf-8")

    msg1 = RawMessage("m1", "Resveratrol - new results", "scholar@google.com", "2026-12-01T10:00:00Z", html)
    msg2 = RawMessage("m2", "Resveratrol - new results", "scholar@google.com", "2026-12-02T10:00:00Z", html)
    store.ingest_messages([msg1, msg2])

    rows = store.query_articles()
    assert len(rows) == 4
    # Mark ONLY one of the two sibling rows for a paper as processed directly in SQL
    target = rows[0]
    with store.connect() as conn:
        conn.execute(
            "UPDATE articles SET processed_at = '2026-12-03T00:00:00Z' WHERE article_key = ?",
            (target["article_key"],),
        )

    unprocessed_rows = store.query_articles(unprocessed_only=True)
    assert len(unprocessed_rows) == 2
    assert store.stats()["unprocessed_articles"] == 2
    alerts = store.list_alerts()
    assert len(alerts) == 1
    assert alerts[0]["unprocessed_count"] == 2


def test_raw_metadata_strips_gmail_payload_blobs_and_connection_closes(tmp_path: Path) -> None:
    import json
    import sqlite3

    import pytest

    store = AlertStore(tmp_path / "alerts.db")
    big_blob = "A" * 50000
    msg = RawMessage(
        message_id="gmail-1",
        thread_id="t-1",
        subject="Curcumin - new results",
        sender="scholaralerts-noreply@google.com",
        received_at="2026-12-01T10:00:00Z",
        html_body="<p>Empty</p>",
        raw_metadata={
            "id": "gmail-1",
            "threadId": "t-1",
            "labelIds": ["INBOX"],
            "internalDate": "1796119200000",
            "snippet": "Short snippet",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": "Curcumin - new results"},
                    {"name": "From", "value": "scholaralerts-noreply@google.com"},
                ],
                "body": {"data": big_blob},
                "parts": [{"mimeType": "text/html", "body": {"data": big_blob}}],
            },
        },
    )
    store.ingest_messages([msg])

    with store.connect() as conn:
        raw_json = conn.execute(
            "SELECT raw_metadata_json FROM messages WHERE message_id = 'gmail-1'"
        ).fetchone()[0]
    # Connection must be closed deterministically after exiting context manager
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    meta = json.loads(raw_json)
    assert len(raw_json) < 1000
    assert "payload" not in meta
    assert "body" not in meta
    assert "parts" not in meta
    assert meta["id"] == "gmail-1"
    assert meta["threadId"] == "t-1"
    assert meta["labelIds"] == ["INBOX"]
    assert meta["snippet"] == "Short snippet"
    assert len(meta["headers"]) == 2


def test_rescan_updates_metadata_and_backfill_preserves_last_seen_at(tmp_path: Path) -> None:
    store = AlertStore(tmp_path / "alerts.db")
    html_v1 = (
        '<html><body><h3><a class="gse_alrt_title" '
        'href="https://pubmed.ncbi.nlm.nih.gov/38912345/">Old Title</a></h3>'
        "<div>A Old - Journal, 2025</div>"
        "<div>Old snippet.</div></body></html>"
    )
    html_v2 = (
        '<html><body><h3><a class="gse_alrt_title" '
        'href="https://pubmed.ncbi.nlm.nih.gov/38912345/">Updated Title</a></h3>'
        "<div>A New, B Author - Journal, 2026</div>"
        "<div>Updated snippet with doi:10.1038/s41598-026-12345-6.</div></body></html>"
    )

    # First ingest newer message
    msg_new = RawMessage("m-new", "Alert", "scholar@google.com", "2026-12-10T10:00:00Z", html_v1)
    store.ingest_messages([msg_new])
    row = store.query_articles()[0]
    store.set_triage_status([row["article_key"]], "selected")

    # Rescan same message with improved parser/content: updates fields, preserves manual triage
    msg_rescan = RawMessage("m-new", "Alert", "scholar@google.com", "2026-12-10T10:00:00Z", html_v2)
    store.ingest_messages([msg_rescan], skip_existing=False)
    after = store.query_articles()
    assert len(after) == 1
    assert after[0]["title"] == "Updated Title"
    assert after[0]["authors_raw"] == "A New, B Author"
    assert after[0]["snippet"].startswith("Updated snippet")
    assert after[0]["pmid"] == "38912345"
    assert after[0]["doi"] == "10.1038/s41598-026-12345-6"
    assert after[0]["status"] == "selected"
    assert after[0]["status_source"] == "manual"

    # Backfill an OLDER email for the same paper -> last_seen_at must NOT move backwards
    msg_old = RawMessage("m-old", "Alert", "scholar@google.com", "2026-11-01T10:00:00Z", html_v2)
    store.ingest_messages([msg_old])
    with store.connect() as conn:
        paper = conn.execute(
            "SELECT first_seen_at, last_seen_at FROM papers WHERE paper_key = ?",
            (after[0]["paper_key"],),
        ).fetchone()
    assert paper["first_seen_at"] == "2026-11-01T10:00:00Z"
    assert paper["last_seen_at"] == "2026-12-10T10:00:00Z"


def test_repair_backup_no_zero_byte_on_error_and_repair_doi_suffixes(tmp_path: Path, monkeypatch) -> None:
    import pytest

    from scholar_alerts.errors import StorageError
    from scholar_alerts.identity import compute_paper_key
    from scholar_alerts.repair import repair_doi_suffixes, repair_oup

    store = AlertStore(tmp_path / "alerts.db")
    html = (FIXTURES / "scholar_alert_basic.html").read_text(encoding="utf-8")
    store.ingest_messages([
        RawMessage("m1", "Resveratrol - new results", "scholar@google.com", "2026-12-01T10:00:00Z", html),
    ])

    # Backup failure must NOT leave behind a 0-byte backup file
    bad_backup = tmp_path / "failed-backup.db"
    monkeypatch.setattr(store, "backup_to", lambda dest: (_ for _ in ()).throw(StorageError("disk full")))
    with pytest.raises(StorageError, match="disk full"):
        repair_oup(store, bad_backup)
    assert not bad_backup.exists()
    monkeypatch.undo()

    # Seed legacy malformed /full and /abstract DOI rows directly to test repair_doi_suffixes
    clean_doi = "10.3389/fnut.2026.99999"
    full_doi = f"{clean_doi}/full"
    abs_doi = f"{clean_doi}/abstract"
    full_pk = "legacy_full_key_0000000000000001"
    abs_pk = "legacy_abs_key_00000000000000002"
    with store.connect() as db:
        db.execute(
            "INSERT INTO papers VALUES (?, 'Curcumin Trial', 'https://frontiersin.org/full', ?, '', 'frontiersin.org', '2026-12-01T10:00:00Z', '2026-12-01T10:00:00Z')",
            (full_pk, full_doi),
        )
        db.execute(
            "INSERT INTO papers VALUES (?, 'Curcumin Trial', 'https://frontiersin.org/abstract', ?, '', 'frontiersin.org', '2026-12-02T10:00:00Z', '2026-12-02T10:00:00Z')",
            (abs_pk, abs_doi),
        )
        db.execute(
            "INSERT INTO articles (article_key,message_id,paper_key,alert_name,title,url,canonical_url,source_host,doi,status,status_source,received_at) "
            "VALUES ('ak-full','m1',?,'Nutrition','Curcumin Trial','https://frontiersin.org/full','https://frontiersin.org/full','frontiersin.org',?,'rejected','manual','2026-12-01T10:00:00Z')",
            (full_pk, full_doi),
        )
        db.execute(
            "INSERT INTO articles (article_key,message_id,paper_key,alert_name,title,url,canonical_url,source_host,doi,status,status_source,received_at) "
            "VALUES ('ak-abs','m1',?,'Nutrition','Curcumin Trial','https://frontiersin.org/abstract','https://frontiersin.org/abstract','frontiersin.org',?,'selected','auto','2026-12-02T10:00:00Z')",
            (abs_pk, abs_doi),
        )

    dry = repair_doi_suffixes(store)
    assert dry["applied"] is False
    assert dry["eligible_rows"] == 2
    assert dry["held_rows"] == 0

    bak = tmp_path / "pre-doi-repair.db"
    applied = repair_doi_suffixes(store, bak)
    assert applied["applied"] is True
    assert applied["eligible_rows"] == 2
    assert bak.is_file() and bak.stat().st_size > 0

    expected_pk = compute_paper_key(doi=clean_doi)
    with store.connect() as db:
        repaired = db.execute(
            "SELECT article_key, paper_key, doi, status, status_source FROM articles WHERE article_key IN ('ak-full', 'ak-abs')"
        ).fetchall()
        assert len(repaired) == 2
        assert all(r["paper_key"] == expected_pk for r in repaired)
        assert all(r["doi"] == clean_doi for r in repaired)
        assert all(r["status"] == "rejected" for r in repaired)
        assert db.execute("SELECT 1 FROM papers WHERE paper_key IN (?, ?)", (full_pk, abs_pk)).fetchall() == []
    assert repair_doi_suffixes(store)["eligible_rows"] == 0
