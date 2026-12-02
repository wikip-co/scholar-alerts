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
    updated_count = store.mark_processed(article_key=key)
    assert updated_count == 2

    # Online backup succeeds and passes integrity_check
    backup = store.backup_to(tmp_path / "backup.db")
    assert backup["integrity"] == "ok"
    assert Path(backup["backup_path"]).is_file()
