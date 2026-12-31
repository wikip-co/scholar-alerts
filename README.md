# scholar-alerts

[Published guide](https://wikip-co.github.io/scholar-alerts/) · [Component guide](lat.md/lat.md) · [Research handbook](https://wikip-co.github.io/wikip-research-project/)

[Architecture, commands, modules and behavior diagrams](docs/diagrams/README.md)

Standalone CLI and Python library for ingesting, parsing, deduplicating, scoring, and querying Google Scholar alert emails in a WAL-mode SQLite database.

## Features

- **Minimal runtime footprint**: Only `beautifulsoup4` + Python 3.12 stdlib (`sqlite3`, `email`, `mailbox`).
- **Pluggable message transports**:
  - `gws` Gmail CLI sync with pagination and recursive MIME base64url HTML extraction.
  - Local `.eml` file, directory, and `.mbox` importer for offline ingestion/backfills.
- **Pure Scholar HTML parser**: Unwraps `scholar.google.com/scholar_url` redirects, extracts `[HTML]`/`[PDF]` format labels, author counts, publication venue/year, snippets, PDF links, and DOI/PMID hints.
- **Query-safe canonical paper identity**: Strips tracking params (`utm_*`, `fbclid`, `gclid`, `ref`) while preserving identity query params (`?id=123`).
- **Domain-agnostic, config-driven scoring**: Word-boundary regex rulesets loaded from JSON (`--rules` / `SCHOLAR_ALERTS_RULES`) — includes an optional starter [examples/biomedical_rules.json](examples/biomedical_rules.json).
- **Safe WAL SQLite storage**: `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, versioned migrations, non-destructive re-ingest upserts (manual triage decisions are never clobbered), and verified online backups.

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

# Manual triage (preserved across future re-syncs)
scholar-alerts triage selected <article_key>
scholar-alerts mark-processed --article-key <article_key>

# Stats & verified online backup
scholar-alerts stats
scholar-alerts backup ./backups/scholar-alerts-backup.db
```

## Tests & Benchmarks

```bash
uv run pytest -v
uv run python benchmarks/bench_offline.py
```

## License

MIT

### Authentication and identity repair

Use native `gws auth login` and check `gws auth status` under the same user as the batch. A configured `SCHOLAR_ALERTS_GWS_FALLBACK` executable may retry an authentication failure on the first listing. Configure it only for the same mailbox. Missing scopes, quota errors and message reads never switch accounts. Keep Vault tokens and exported credentials out of this project.

`scholar-alerts repair-oup --db PATH` previews legacy Oxford DOI corrections. Add `--apply-with-backup NEW_PATH` to create an integrity-checked backup and apply the unambiguous groups transactionally. This is URL normalization, with no DOI registry lookup. Review held groups before assigning conflicting identities. New alerts inherit a unanimous manual sibling decision. Processed siblings are excluded from unprocessed searches.

### Catching up after a gap

A normal Gmail sync applies `--max-messages` to distinct unseen messages. It pages past IDs already stored, so consecutive runs with the same date window can reach older messages. Set `--days-back` to cover the gap. Each group of 20 fetched messages commits independently. If Gmail stops responding, rerun the same command after the service recovers. Completed groups remain in SQLite. Use `--rescan` only for deliberate reprocessing, as that includes previously stored IDs in the cap.
