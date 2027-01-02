# scholar-alerts

Track Google Scholar alert emails separately from the canonical papers they cite so repeated alerts never clobber human triage.

## Operating rule

Keep inbox identity distinct from paper triage, filter stored message IDs before capping a sync, and commit small batches with compact metadata.

- Start at [[src/scholar_alerts/store.py#AlertStore]] for storage, queries, and transactional batch ingestion.
- Check [[src/scholar_alerts/identity.py#normalize_doi]] for canonical DOI suffix stripping and `paper_key` generation.
- Check [[src/scholar_alerts/repair.py#repair_doi_suffixes]] for dry-run and transactional backup-first DOI repairs.
- See the [system handbook](https://wikip-co.github.io/wikip-research-project/) for handoffs and [component diagrams](https://github.com/wikip-co/scholar-alerts/tree/main/docs/diagrams) for local views.

## Safety stops and invariants

Guard database size, triage integrity, and query consistency at ingestion and repair boundaries.

- **DOI normalization**: Strips trailing `/full`, `/abstract`, `/pdf`, `.pdf`, `.full`, `/epdf`, `/html` and unbalanced punctuation while preserving balanced parentheses.
- **Sibling processed parity**: Marking any article processed excludes all sibling rows sharing the same `paper_key` across `stats()`, `list_alerts()`, and `query_articles()`.
- **Compact metadata**: `sanitize_raw_metadata` strips Gmail MIME/HTML payload blobs (`body`, `parts`, `html_body`, `raw`, `data`) to prevent multi-gigabyte SQLite bloat.
- **Non-destructive `--rescan`**: Refreshes fields, scores, and `raw_metadata_json` in-place while keeping `last_seen_at` non-regressing and never overwriting `status_source = 'manual'`.
- **Safe boundaries**: Rejects `--days-back <= 0`, loads `SCHOLAR_ALERTS_GWS_FALLBACK` from env files for initial-listing auth retry only, uses atomic `0600` verified backups before repair writes, and closes SQLite/`.mbox` handles via `closing()`.

## Verification

Replay duplicate messages, suffixed DOIs, and sibling-processed rows against an isolated SQLite store before touching production data.

Follow [[tests/test_store.py]] for ingestion, sibling parity, compact metadata, and transactional repair checks.

## Explore

Trace one intake operation across the commands, storage path, and component diagrams.

- [[operation|From inbox to queue]]
- [[diagrams|Architecture and behavior]]
- [All components](https://wikip-co.github.io/wikip-research-project/repositories/)
