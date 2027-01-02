# From inbox to queue

Start in [[src/scholar_alerts/cli.py]] to route mail sync, offline import, queue queries, triage, backups, and DOI repairs.

- **Inputs**: Gmail via `gws` (`sync`, requiring `--days-back >= 1`), local `.eml`/`.mbox` files (`import-eml`), or saved alert HTML (`parse` without touching SQLite).
- **Extraction**: [[src/scholar_alerts/parser.py]] extracts the alert topic, unwrapped candidate URLs, snippets, and format tags.
- **Identity**: [[src/scholar_alerts/identity.py#normalize_doi]] strips tracking params and trailing publisher DOI suffixes (`/full`, `/abstract`, `/pdf`, `.pdf`, `.full`, `/epdf`, `/html`) while preserving balanced parentheses so repeated alerts share one `paper_key`.
- **Storage**: [[src/scholar_alerts/store.py#AlertStore]] strips large MIME/HTML blobs via `sanitize_raw_metadata`, commits in batches of 20, preserves manual triage on `--rescan` with non-regressing `last_seen_at`, and closes connections via `closing()`.
- **Auth fallback**: `SCHOLAR_ALERTS_GWS_FALLBACK` (from env or `--env-file`) retries `gws_auth_required` on the initial ID listing only and never switches accounts mid-sync.

## Troubleshooting and verification

Trace `existing_message_ids`, `ingest_messages`, `list_alerts`, `stats`, and `query_articles` in [[src/scholar_alerts/store.py#AlertStore]] in order.

- **Duplicate counts**: Replay one message and compare `stats` before and after; inspect transport filtering and `normalize_doi` before altering scoring rules.
- **Sibling processed mismatch**: Check `paper_key` equality — `stats()`, `list_alerts()`, and `query_articles(unprocessed_only=True)` all exclude rows when any sibling sharing `paper_key` has `processed_at IS NOT NULL`.
- **Suffixed DOI cleanup**: Run `repair-dois` (dry run) in [[src/scholar_alerts/repair.py#repair_doi_suffixes]] first; pass `--apply-with-backup NEW_PATH` for an atomic `0600` verified backup before transactional merge. Held groups indicate title mismatches or conflicting manual triage.
- **DB bloat check**: Confirm `messages.raw_metadata_json` stores only compact Gmail headers/fields rather than raw MIME payloads; `--rescan` refreshes stored metadata in-place.

See [[diagrams|the system views]] and [[lat|the component overview]].
