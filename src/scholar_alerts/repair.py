"""Conservative, transactional repair of legacy Oxford and suffixed DOI identities."""
from __future__ import annotations

import os
import tempfile
from collections import defaultdict
from pathlib import Path

from .errors import InvalidArgumentError
from .identity import compute_paper_key, normalize_doi, normalize_title_key
from .store import AlertStore


def _atomic_verified_backup(store: AlertStore, backup: Path) -> None:
    """Create a 0600 verified backup atomically so failures never leave a 0-byte file."""
    dest = backup.expanduser().resolve()
    if dest.exists():
        raise InvalidArgumentError("Specify a new backup path")
    dest.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.name}.",
        suffix=".tmp",
        dir=str(dest.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        store.backup_to(tmp_path)
        if dest.exists():
            raise InvalidArgumentError("Specify a new backup path")
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def repair_oup(store: AlertStore, backup: Path | None = None) -> dict:
    if backup is not None:
        _atomic_verified_backup(store, backup)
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
            if (
                len(old) != 1
                or len(titles) != 1
                or "" in titles
                or doi in existing
                or db.execute("SELECT 1 FROM papers WHERE paper_key=?", (new,)).fetchone()
            ):
                held += len(rows)
                continue
            key = next(iter(old))
            paper = db.execute("SELECT * FROM papers WHERE paper_key=?", (key,)).fetchone()
            if (
                not paper
                or not paper["doi"].lower().startswith(doi + "/")
                or db.execute("SELECT count(*) FROM articles WHERE paper_key=?", (key,)).fetchone()[0] != len(rows)
            ):
                held += len(rows)
                continue
            if backup:
                db.execute(
                    """INSERT INTO papers (paper_key,title,canonical_url,doi,pmid,
                            source_host,first_seen_at,last_seen_at)
                            SELECT ?,title,canonical_url,?,pmid,source_host,first_seen_at,last_seen_at
                            FROM papers WHERE paper_key=?""",
                    (new, doi, key),
                )
                db.execute("UPDATE articles SET paper_key=?, doi=? WHERE paper_key=?", (new, doi, key))
                db.execute("DELETE FROM papers WHERE paper_key=?", (key,))
            updated += len(rows)
        if backup and db.execute("PRAGMA foreign_key_check").fetchone():
            raise InvalidArgumentError("Foreign key check failed")
    return {
        "applied": bool(backup),
        "eligible_rows": updated,
        "held_rows": held,
        "candidate_dois": len(grouped),
    }


def repair_doi_suffixes(store: AlertStore, backup: Path | None = None) -> dict:
    """Safely normalize malformed suffixed DOIs (/full, /abstract, /pdf, .pdf, /epdf, /html).

    Runs as a read-only dry run when backup is None; applies transactionally after
    creating a verified 0600 backup when backup is provided. Ambiguous merges
    (conflicting manual triage decisions or mismatched titles) are held rather
    than overwritten.
    """
    if backup is not None:
        _atomic_verified_backup(store, backup)

    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE" if backup else "BEGIN")
        grouped: dict[str, list] = defaultdict(list)
        for row in db.execute("SELECT * FROM articles WHERE doi != ''"):
            raw_doi = str(row["doi"])
            clean_doi = normalize_doi(raw_doi)
            if clean_doi and clean_doi.lower() != raw_doi.lower():
                grouped[clean_doi.lower()].append(row)

        held = 0
        updated = 0
        merged_papers = 0

        for rows in grouped.values():
            clean_doi = normalize_doi(str(rows[0]["doi"]))
            new_key = compute_paper_key(doi=clean_doi)
            old_keys = {str(r["paper_key"]) for r in rows}

            # Verify title consistency across affected articles (and any existing target paper)
            titles = {normalize_title_key(str(r["title"])) for r in rows}
            target_paper = db.execute(
                "SELECT * FROM papers WHERE paper_key = ?", (new_key,)
            ).fetchone()
            if target_paper:
                target_articles = db.execute(
                    "SELECT title, status, status_source FROM articles WHERE paper_key = ?",
                    (new_key,),
                ).fetchall()
                for ta in target_articles:
                    titles.add(normalize_title_key(str(ta["title"])))
                if not target_articles and target_paper["title"]:
                    titles.add(normalize_title_key(str(target_paper["title"])))

            # Check for conflicting manual triage statuses across old + target keys
            all_keys = old_keys | {new_key}
            placeholders = ",".join("?" for _ in all_keys)
            manual_statuses = {
                str(r[0])
                for r in db.execute(
                    f"SELECT DISTINCT status FROM articles WHERE paper_key IN ({placeholders}) AND status_source = 'manual'",
                    list(all_keys),
                ).fetchall()
            }

            if len(titles) != 1 or "" in titles or len(manual_statuses) > 1:
                held += len(rows)
                continue

            if backup:
                old_papers = db.execute(
                    f"SELECT * FROM papers WHERE paper_key IN ({','.join('?' for _ in old_keys)})",
                    list(old_keys),
                ).fetchall()
                all_first = [str(p["first_seen_at"]) for p in old_papers if p["first_seen_at"]]
                all_last = [str(p["last_seen_at"]) for p in old_papers if p["last_seen_at"]]
                if target_paper:
                    if target_paper["first_seen_at"]:
                        all_first.append(str(target_paper["first_seen_at"]))
                    if target_paper["last_seen_at"]:
                        all_last.append(str(target_paper["last_seen_at"]))
                    db.execute(
                        """UPDATE papers
                           SET doi = CASE WHEN doi = '' THEN ? ELSE doi END,
                               first_seen_at = ?,
                               last_seen_at = ?
                           WHERE paper_key = ?""",
                        (clean_doi, min(all_first), max(all_last), new_key),
                    )
                    merged_papers += 1
                else:
                    seed = old_papers[0]
                    db.execute(
                        """INSERT INTO papers (
                               paper_key, title, canonical_url, doi, pmid,
                               source_host, first_seen_at, last_seen_at
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_key,
                            seed["title"],
                            seed["canonical_url"],
                            clean_doi,
                            seed["pmid"],
                            seed["source_host"],
                            min(all_first),
                            max(all_last),
                        ),
                    )

                article_keys = [str(r["article_key"]) for r in rows]
                db.execute(
                    f"UPDATE articles SET paper_key = ?, doi = ? WHERE article_key IN ({','.join('?' for _ in article_keys)})",
                    [new_key, clean_doi, *article_keys],
                )

                # Propagate unambiguous manual triage decision to non-manual siblings
                if len(manual_statuses) == 1:
                    sole_status = next(iter(manual_statuses))
                    db.execute(
                        "UPDATE articles SET status = ?, status_source = 'inherited' WHERE paper_key = ? AND status_source != 'manual'",
                        (sole_status, new_key),
                    )

                # Remove orphaned old paper rows that no longer have articles pointing to them
                for old_key in old_keys:
                    if old_key == new_key:
                        continue
                    remaining = db.execute(
                        "SELECT count(*) FROM articles WHERE paper_key = ?", (old_key,)
                    ).fetchone()[0]
                    if remaining == 0:
                        db.execute("DELETE FROM papers WHERE paper_key = ?", (old_key,))

            updated += len(rows)

        if backup and db.execute("PRAGMA foreign_key_check").fetchone():
            raise InvalidArgumentError("Foreign key check failed")

    return {
        "applied": bool(backup),
        "eligible_rows": updated,
        "held_rows": held,
        "candidate_dois": len(grouped),
        "merged_papers": merged_papers,
    }
