from __future__ import annotations

import json
from pathlib import Path

from scholar_alerts.cli import main

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_cli_parse_import_query_triage_and_backup(tmp_path: Path, capsys) -> None:
    db = tmp_path / "cli.db"
    rules = EXAMPLES / "biomedical_rules.json"

    # 1. Pure parse command (no DB touched)
    assert main(["parse", str(FIXTURES / "scholar_alert_basic.html"), "--rules", str(rules), "--compact"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["ok"] is True
    assert parsed["result"]["count"] == 2
    assert not db.exists()

    # 2. Import .eml into SQLite
    assert main(["import-eml", str(FIXTURES / "sample_alert.eml"), "--db", str(db), "--rules", str(rules), "--compact"]) == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["result"]["articles_inserted"] == 1

    # 3. Query articles
    assert main(["articles", "--db", str(db), "--status", "selected", "--open-access", "--compact"]) == 0
    queried = json.loads(capsys.readouterr().out)
    assert queried["result"]["count"] == 1
    art_key = queried["result"]["articles"][0]["article_key"]

    # 4. Triage & stats
    assert main(["triage", "rejected", art_key, "--db", str(db), "--compact"]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["updated"] == 1

    assert main(["stats", "--db", str(db), "--compact"]) == 0
    stats = json.loads(capsys.readouterr().out)["result"]
    assert stats["by_status"]["rejected"] == 1

    # 5. Backup
    bak = tmp_path / "cli-backup.db"
    assert main(["backup", str(bak), "--db", str(db), "--compact"]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["integrity"] == "ok"
