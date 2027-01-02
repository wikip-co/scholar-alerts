# scholar-alerts

[Published guide](https://wikip-co.github.io/scholar-alerts/) · [Component guide](lat.md/lat.md) · [Research handbook](https://wikip-co.github.io/wikip-research-project/)

[Architecture, commands, modules and behavior diagrams](docs/diagrams/README.md)

Standalone CLI and Python library for ingesting, parsing, deduplicating, scoring, and querying Google Scholar alert emails in a WAL-mode SQLite database.

## At a Glance

- **Inputs**: Gmail Scholar alerts via `gws`, local `.eml` files/directories, `.mbox` archives, or raw alert HTML (`parse`), plus an optional JSON scoring ruleset (`--rules` / `SCHOLAR_ALERTS_RULES`).
- **Pipeline**: Fetch unseen message IDs → parse Scholar redirect links and snippets → normalize canonical DOI/URL/title keys → score with word-boundary regex rules → strip large MIME/HTML blobs from `raw_metadata_json` → commit in batches of 20.
- **Outputs**: WAL SQLite queue (`messages`, `papers`, `articles`) with structured JSON CLI responses and integrity-checked online backups.
- **Safety stops**: Rejects `--days-back <= 0`, preserves `status_source = 'manual'` across re-syncs/`--rescan`, excludes processed sibling `paper_key` rows consistently across all queries/counts, and holds ambiguous DOI repair merges.

## Features

- **Minimal runtime footprint**: Only `beautifulsoup4` + Python 3.12 stdlib (`sqlite3`, `email`, `mailbox`), with deterministic `contextlib.closing()` cleanup on SQLite connections, backup targets, and `.mbox` handles.
- **Pluggable message transports**:
  - `gws` Gmail CLI sync with pagination, recursive MIME base64url HTML extraction, `--days-back >= 1` validation, and optional `SCHOLAR_ALERTS_GWS_FALLBACK` (loaded from env or `--env-file`) for auth retry on initial listing only.
  - Local `.eml` file, directory, and `.mbox` importer for offline ingestion and backfills.
- **Canonical paper identity & DOI normalization**:
  - Unwraps `scholar.google.com/scholar_url` redirects, strips tracking params (`utm_*`, `fbclid`, `gclid`, `ref`), and preserves identity query params (`?id=123`).
  - Normalizes DOIs by stripping trailing publisher path/format suffixes (`/full`, `/abstract`, `/pdf`, `.pdf`, `.full`, `/epdf`, `/html`) and unbalanced trailing punctuation while preserving balanced parentheses inside DOIs.
- **Compact WAL SQLite storage**:
  - `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, and versioned migrations.
  - Sanitizes `raw_metadata_json` by stripping raw Gmail MIME/HTML payload blobs (`body`, `parts`, `html_body`, `raw`, `data`) while retaining compact message metadata (`id`, `threadId`, `labelIds`, `internalDate`, `snippet`, `headers`), preventing multi-gigabyte database bloat.
  - Non-destructive `--rescan` upserts propagate updated article metadata, DOI/PMID/PDF fields, and scores, keep `first_seen_at = MIN(...)` and non-regressing `last_seen_at = MAX(...)`, match unique `(message_id, canonical_url)` rows in-place, and never overwrite manual triage decisions.
- **Consistent sibling-processed exclusion**: `stats`, `alerts`, and `articles --unprocessed` share the same sibling `paper_key` exclusion predicate, so marking any alert row processed excludes all sibling rows for that paper.
- **Domain-agnostic, config-driven scoring**: Word-boundary regex rulesets loaded from JSON — includes a starter [examples/biomedical_rules.json](examples/biomedical_rules.json).
- **Transactional DOI identity repair**: `repair-dois` and `repair-oup` preview fixes by default and apply unambiguous repairs transactionally after creating an atomic `0600` integrity-checked backup.

## Installation

```bash
uv sync
uv sync --group dev  # pytest + ruff
```

## CLI Usage

```bash
# Sync recent Scholar alerts from Gmail via gws using an optional scoring ruleset
scholar-alerts sync --days-back 7 --rules examples/biomedical_rules.json --db ./alerts.db

# Import local .eml / .mbox files offline
scholar-alerts import-eml ./emails/ --rules examples/biomedical_rules.json --db ./alerts.db

# Parse a single Scholar alert HTML file without touching SQLite
scholar-alerts parse alert.html --rules examples/biomedical_rules.json

# Query high-scoring, open-access, unprocessed articles
scholar-alerts articles --status selected --min-score 6 --open-access --unprocessed --limit 25

# Manual triage (preserved across future re-syncs and --rescan)
scholar-alerts triage selected <article_key>
scholar-alerts mark-processed --article-key <article_key>

# Stats, verified online backup, and transactional DOI repair
scholar-alerts stats
scholar-alerts backup ./backups/scholar-alerts-backup.db
scholar-alerts repair-dois --db ./alerts.db
scholar-alerts repair-dois --db ./alerts.db --apply-with-backup ./backups/pre-doi-repair.db
```

## Operational Notes

### Authentication and `SCHOLAR_ALERTS_GWS_FALLBACK`

- Use native `gws auth login` and verify `gws auth status` under the same user that runs the batch.
- Configure `SCHOLAR_ALERTS_GWS_FALLBACK` in the environment or via `--env-file` if you need a fallback executable when the initial Gmail listing returns `gws_auth_required`.
- The fallback is only attempted before any message is read and only for the same mailbox; missing scopes, quota errors, and message reads never switch binaries.
- Keep Vault tokens and exported credentials out of this repository.

### Identity repair (`repair-dois` and `repair-oup`)

- `scholar-alerts repair-dois --db PATH` previews malformed suffixed DOIs (`/full`, `/abstract`, `/pdf`, `.pdf`, `.full`, `/epdf`, `/html`) without mutating SQLite.
- `scholar-alerts repair-oup --db PATH` previews legacy Oxford DOI path corrections.
- Pass `--apply-with-backup NEW_PATH` to create an atomic `0600` integrity-checked backup (written to a sibling temp file and swapped with `os.replace`, so failed backups never leave a 0-byte file) before applying unambiguous updates transactionally.
- Both repairs normalize URLs/DOIs locally with no external registry lookup. Groups with mismatched titles or conflicting manual triage decisions are held for review rather than merged; unanimous manual triage decisions propagate to non-manual siblings.

### Catching up after a gap

- Normal `sync` applies `--max-messages` to distinct unseen message IDs and skips IDs already in SQLite, so consecutive runs over the same window reach older gaps.
- Pass a positive `--days-back` (`>= 1`; `<= 0` raises `InvalidArgumentError`) covering the gap.
- Messages commit in batches of 20; if Gmail stalls mid-run, rerun the same command and already-committed batches remain intact.
- Use `--rescan` only for deliberate reprocessing: it includes stored message IDs in the cap, refreshes metadata/scores/DOI fields in-place, keeps `last_seen_at` non-regressing, and preserves manual triage.

## Tests & Benchmarks

```bash
uv run pytest -v
uv run python benchmarks/bench_offline.py
```

## License

MIT
