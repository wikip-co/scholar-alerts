from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from itertools import batched
from pathlib import Path
from typing import Any

from .config import AlertsConfig
from .errors import ScholarAlertsError
from .models import TRIAGE_STATUSES, SyncSummary
from .parser import parse_scholar_alert_html
from .scoring import ScoringRules
from .store import AlertStore
from .transport.eml import EmlMessageSource
from .transport.gws import GwsGmailSource


def _package_version() -> str:
    try:
        return version("scholar-alerts")
    except PackageNotFoundError:
        return "0.1.0"


def _emit_json(payload: dict[str, Any], *, compact: bool, stream: Any) -> None:
    if compact:
        print(json.dumps(payload, separators=(",", ":")), file=stream)
    else:
        print(json.dumps(payload, indent=2), file=stream)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=argparse.SUPPRESS, help="Path to SQLite database.")
    common.add_argument("--rules", default=argparse.SUPPRESS, help="Optional JSON scoring ruleset file.")
    common.add_argument("--env-file", default=argparse.SUPPRESS, help="Optional .env file.")
    common.add_argument("--compact", action="store_true", default=argparse.SUPPRESS, help="Compact JSON output.")

    parser = argparse.ArgumentParser(
        prog="scholar-alerts",
        description="Ingest, parse, deduplicate, score, and query Google Scholar alerts into WAL SQLite.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_package_version()}")
    parser.add_argument("--db", default=None, help="Path to SQLite database.")
    parser.add_argument("--rules", default=None, help="Optional JSON scoring ruleset file.")
    parser.add_argument("--env-file", default=None, help="Optional .env file.")
    parser.add_argument("--compact", action="store_true", default=False, help="Compact JSON output.")

    sub = parser.add_subparsers(dest="command", required=True)

    # sync (Gmail via gws)
    sync_p = sub.add_parser("sync", parents=[common], help="Sync Scholar alert emails from Gmail via gws.")
    sync_p.add_argument("--query", help="Override Gmail search query.")
    sync_p.add_argument("--days-back", type=int, help="Only sync messages newer than N days.")
    sync_p.add_argument("--max-messages", type=int, default=100, help="Maximum unseen messages to fetch, or all matching messages up to this cap with --rescan.")
    sync_p.add_argument("--rescan", action="store_true", help="Re-parse messages already stored (preserves manual triage).")

    # import-eml
    eml_p = sub.add_parser("import-eml", parents=[common], help="Import local .eml file, directory, or .mbox.")
    eml_p.add_argument("path", help="Path to .eml file, directory of .eml files, or .mbox archive.")
    eml_p.add_argument("--max-messages", type=int, help="Optional cap on imported messages.")
    eml_p.add_argument("--rescan", action="store_true", help="Re-parse already-imported messages.")

    # parse (pure offline HTML parser)
    parse_p = sub.add_parser("parse", parents=[common], help="Parse a Scholar alert HTML file without touching SQLite.")
    parse_p.add_argument("html_file", help="Path to Scholar alert HTML file.")
    parse_p.add_argument("--subject", default="", help="Optional email subject fallback for alert name.")

    # alerts
    sub.add_parser("alerts", parents=[common], help="List Scholar alert topics and article counts.")

    # articles
    art_p = sub.add_parser("articles", parents=[common], help="Query parsed articles with filters.")
    art_p.add_argument("--status", choices=sorted(TRIAGE_STATUSES), help="Filter by triage status.")
    art_p.add_argument("--alert-name", help="Filter by Scholar alert name.")
    art_p.add_argument("--source-host", help="Filter by source domain (e.g. mdpi.com).")
    art_p.add_argument("--min-score", type=int, help="Minimum relevance score.")
    art_p.add_argument("--open-access", action="store_true", help="Only open-access hosts.")
    art_p.add_argument("--unprocessed", action="store_true", help="Only unprocessed articles.")
    art_p.add_argument("--search", help="Substring search across title, snippet, authors.")
    art_p.add_argument("--limit", type=int, default=50, help="Max results (default: 50).")
    art_p.add_argument("--offset", type=int, default=0, help="Pagination offset.")

    # triage
    triage_p = sub.add_parser("triage", parents=[common], help="Set manual triage status for one or more articles.")
    triage_p.add_argument("status", choices=sorted(TRIAGE_STATUSES), help="Target triage status.")
    triage_p.add_argument("article_keys", nargs="+", help="One or more article_key values.")

    # mark-processed
    proc_p = sub.add_parser("mark-processed", parents=[common], help="Mark an article (and sibling alerts for the same paper) as processed.")
    proc_p.add_argument("--article-key", help="Article key.")
    proc_p.add_argument("--paper-key", help="Canonical paper key.")

    repair = sub.add_parser("repair-oup", parents=[common], help="Preview Oxford DOI repair.")
    repair.add_argument("--apply-with-backup", type=Path, help="Apply only unambiguous repairs after verified backup.")

    repair_dois = sub.add_parser("repair-dois", parents=[common], help="Preview malformed suffixed DOI repair (/full, /abstract, .pdf, etc.).")
    repair_dois.add_argument("--apply-with-backup", type=Path, help="Apply only unambiguous repairs after verified backup.")

    # stats
    sub.add_parser("stats", parents=[common], help="Show database statistics and health.")

    # backup
    bak_p = sub.add_parser("backup", parents=[common], help="Perform a verified online SQLite backup.")
    bak_p.add_argument("destination", help="Output path for the backup .db file.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    compact: bool = args.compact

    try:
        cfg = AlertsConfig.from_env(env_file=args.env_file)
        db_path = Path(args.db).expanduser() if args.db else cfg.db_path
        rules_path = Path(args.rules).expanduser() if args.rules else cfg.rules_path
        rules = ScoringRules.from_file(rules_path) if rules_path else ScoringRules.neutral()

        if args.command == "parse":
            raw_html = Path(args.html_file).expanduser().read_text(encoding="utf-8", errors="replace")
            alert = parse_scholar_alert_html(raw_html, subject=args.subject)
            items = []
            for art in alert.articles:
                d = art.to_dict()
                d["scoring"] = rules.score_article(art).to_dict()
                items.append(d)
            _emit_json(
                {
                    "ok": True,
                    "result": {
                        "alert_name": alert.alert_name,
                        "count": len(items),
                        "rules": rules.name,
                        "articles": items,
                    },
                },
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        store = AlertStore(db_path)

        if args.command == "repair-oup":
            from .repair import repair_oup
            summary = repair_oup(store, args.apply_with_backup)
            _emit_json({"ok": True, "result": summary}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "repair-dois":
            from .repair import repair_doi_suffixes
            summary = repair_doi_suffixes(store, args.apply_with_backup)
            _emit_json({"ok": True, "result": summary}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "sync":
            source = GwsGmailSource(
                gws_bin=cfg.gws_bin,
                gws_fallback=cfg.gws_fallback,
                query=args.query or cfg.gmail_query,
                days_back=args.days_back,
            )
            existing = set() if args.rescan else store.existing_message_ids()
            msgs = source.iter_messages(existing_ids=existing, max_messages=args.max_messages)
            # Fetch outside SQLite write transactions. A later transport failure
            # leaves completed batches durable, and the next sync skips their IDs.
            totals = SyncSummary(0, 0, 0, 0, 0, 0).to_dict()
            for batch in batched(msgs, 20):
                result = store.ingest_messages(batch, rules=rules, skip_existing=not args.rescan)
                for key, count in result.to_dict().items():
                    totals[key] += count
            _emit_json({"ok": True, "result": totals}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "import-eml":
            source = EmlMessageSource(args.path)
            existing = set() if args.rescan else store.existing_message_ids()
            msgs = source.iter_messages(existing_ids=existing, max_messages=args.max_messages)
            summary = store.ingest_messages(msgs, rules=rules, skip_existing=not args.rescan)
            _emit_json({"ok": True, "result": summary.to_dict()}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "alerts":
            _emit_json({"ok": True, "result": store.list_alerts()}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "articles":
            rows = store.query_articles(
                status=args.status,
                alert_name=args.alert_name,
                source_host=args.source_host,
                min_score=args.min_score,
                open_access_only=args.open_access,
                unprocessed_only=args.unprocessed,
                search=args.search,
                limit=args.limit,
                offset=args.offset,
            )
            _emit_json(
                {"ok": True, "result": {"count": len(rows), "articles": rows}},
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        if args.command == "triage":
            updated = store.set_triage_status(args.article_keys, args.status)
            _emit_json(
                {"ok": True, "result": {"updated": updated, "status": args.status}},
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        if args.command == "mark-processed":
            updated = store.mark_processed(article_key=args.article_key, paper_key=args.paper_key)
            _emit_json(
                {"ok": True, "result": {"updated": updated}},
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        if args.command == "stats":
            _emit_json({"ok": True, "result": store.stats()}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "backup":
            _emit_json(
                {"ok": True, "result": store.backup_to(args.destination)},
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        raise ScholarAlertsError(f"Unknown command: {args.command}")
    except ScholarAlertsError as exc:
        _emit_json(
            {"ok": False, "code": exc.code, "error": str(exc)},
            compact=compact,
            stream=sys.stderr,
        )
        return 1
    except Exception as exc:
        _emit_json(
            {"ok": False, "code": "unexpected_error", "error": str(exc)},
            compact=compact,
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
