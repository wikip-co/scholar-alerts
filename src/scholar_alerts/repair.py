"""Conservative, transactional repair of legacy Oxford article identities."""
from collections import defaultdict
from pathlib import Path

from .errors import InvalidArgumentError
from .identity import compute_paper_key, normalize_doi, normalize_title_key
from .store import AlertStore


def repair_oup(store: AlertStore, backup: Path | None = None) -> dict:
    if backup is not None:
        if backup.exists():
            raise InvalidArgumentError("Specify a new backup path")
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.touch(mode=0o600, exist_ok=False)
        store.backup_to(backup)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE" if backup else "BEGIN")
        grouped = defaultdict(list)
        for row in db.execute("SELECT * FROM articles WHERE source_host='academic.oup.com'"):
            doi = normalize_doi(row["url"]).lower()
            # Only undo a page-id extension of the same DOI, never replace a different DOI.
            if doi.startswith("10.1093/") and row["doi"].lower().startswith(doi + "/"):
                grouped[doi].append(row)
        held = updated = 0
        existing = {r[0] for r in db.execute("SELECT lower(doi) FROM papers WHERE doi != ''")}
        for doi, rows in grouped.items():
            old = {r["paper_key"] for r in rows}
            new = compute_paper_key(doi=doi)
            titles = {normalize_title_key(r["title"]) for r in rows}
            if (len(old) != 1 or len(titles) != 1 or "" in titles
                    or doi in existing or db.execute("SELECT 1 FROM papers WHERE paper_key=?", (new,)).fetchone()):
                held += len(rows)
                continue
            key = next(iter(old))
            paper = db.execute("SELECT * FROM papers WHERE paper_key=?", (key,)).fetchone()
            if (not paper or not paper["doi"].lower().startswith(doi + "/")
                    or db.execute("SELECT count(*) FROM articles WHERE paper_key=?", (key,)).fetchone()[0] != len(rows)):
                held += len(rows)
                continue
            if backup:
                db.execute("""INSERT INTO papers (paper_key,title,canonical_url,doi,pmid,
                            source_host,first_seen_at,last_seen_at)
                            SELECT ?,title,canonical_url,?,pmid,source_host,first_seen_at,last_seen_at
                            FROM papers WHERE paper_key=?""", (new, doi, key))
                db.execute("UPDATE articles SET paper_key=?, doi=? WHERE paper_key=?", (new, doi, key))
                db.execute("DELETE FROM papers WHERE paper_key=?", (key,))
            updated += len(rows)
        if backup and db.execute("PRAGMA foreign_key_check").fetchone():
            raise InvalidArgumentError("Foreign key check failed")
    return {"applied": bool(backup), "eligible_rows": updated, "held_rows": held,
            "candidate_dois": len(grouped)}
