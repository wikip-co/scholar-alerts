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
