#!/usr/bin/env python3
"""Offline parse, scoring, and WAL SQLite scale benchmark for scholar-alerts."""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from scholar_alerts.models import RawMessage
from scholar_alerts.parser import parse_scholar_alert_html
from scholar_alerts.scoring import ScoringRules
from scholar_alerts.store import AlertStore

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _make_synthetic_alert_html(msg_idx: int, articles_per_email: int = 10) -> str:
    blocks = []
    for i in range(articles_per_email):
        idx = msg_idx * articles_per_email + i
        if idx % 3 == 0:
            host = "www.mdpi.com"
            title = f"Randomized controlled trial of compound {idx} in human patients"
            snippet = "Double-blind placebo-controlled clinical trial measuring inflammation biomarkers."
            authors = "A. One, B. Two, C. Three, D. Four - Nutrients, 2026"
        elif idx % 3 == 1:
            host = "ag.example.org"
            title = f"Broiler poultry feed additive {idx} in chickens"
            snippet = "Crop diet study in livestock."
            authors = "Single Author - Poultry Science, 2026"
        else:
            host = "pmc.ncbi.nlm.nih.gov"
            title = f"Observational evaluation of metabolic biomarker {idx}"
            snippet = "Adult cohort followed for 5 years."
            authors = "J. Doe, K. Roe - PLOS ONE, 2026"
        blocks.append(
            f'<h3><span>[HTML]</span><a class="gse_alrt_title" '
            f'href="https://scholar.google.com/scholar_url?url=https%3A%2F%2F{host}%2Fart%2F{idx}%3Futm_source%3Dgs">'
            f"{title}</a></h3><div>{authors}</div><div>{snippet}</div>"
        )
    return (
        f"<html><body>{''.join(blocks)}"
        f'<a href="https://scholar.google.com/scholar?q=topic-{msg_idx % 20}">[Topic {msg_idx % 20}]</a>'
        "</body></html>"
    )


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def run_benchmark(scale: int) -> dict[str, Any]:
    rules = ScoringRules.from_file(EXAMPLES / "biomedical_rules.json")
    articles_per_email = 10
    num_messages = max(1, scale // articles_per_email)

    messages = [
        RawMessage(
            message_id=f"bench-msg-{i}",
            subject=f"Topic {i % 20} - new results",
            sender="scholaralerts-noreply@google.com",
            received_at=f"2026-12-01T{(i % 24):02d}:{(i % 60):02d}:00Z",
            html_body=_make_synthetic_alert_html(i, articles_per_email),
        )
        for i in range(num_messages)
    ]

    # 1. Pure HTML parse throughput
    t0 = time.perf_counter()
    parsed_articles = []
    for m in messages:
        parsed_articles.extend(parse_scholar_alert_html(m.html_body, subject=m.subject).articles)
    parse_s = time.perf_counter() - t0

    # 2. Pure scoring throughput
    t1 = time.perf_counter()
    for art in parsed_articles:
        rules.score_article(art)
    score_s = time.perf_counter() - t1

    # 3. WAL SQLite ingest + indexed query latency
    with tempfile.TemporaryDirectory(prefix="scholar-alerts-bench-") as tmp:
        store = AlertStore(Path(tmp) / "bench.db")
        t2 = time.perf_counter()
        summary = store.ingest_messages(messages, rules=rules)
        ingest_s = time.perf_counter() - t2

        query_ms: list[float] = []
        for i in range(50):
            qs = time.perf_counter()
            store.query_articles(
                status="selected",
                min_score=6,
                open_access_only=True,
                unprocessed_only=True,
                limit=50,
                offset=(i % 5) * 50,
            )
            query_ms.append((time.perf_counter() - qs) * 1000.0)

        search_ms: list[float] = []
        for term in ("biomarker", "compound 12", "Nutrients", "clinical trial", "cohort"):
            for _ in range(5):
                ss = time.perf_counter()
                store.query_articles(search=term, limit=50)
                search_ms.append((time.perf_counter() - ss) * 1000.0)

    total_articles = len(parsed_articles)
    return {
        "scale_articles": total_articles,
        "messages": num_messages,
        "parse": {
            "seconds": round(parse_s, 4),
            "articles_per_sec": round(total_articles / parse_s, 1) if parse_s else 0.0,
        },
        "score": {
            "seconds": round(score_s, 4),
            "articles_per_sec": round(total_articles / score_s, 1) if score_s else 0.0,
        },
        "sqlite_wal_ingest": {
            "seconds": round(ingest_s, 4),
            "articles_inserted": summary.articles_inserted,
            "articles_per_sec": round(summary.articles_inserted / ingest_s, 1) if ingest_s else 0.0,
        },
        "indexed_query_ms": {
            "p50": round(statistics.median(query_ms), 3),
            "p95": round(_percentile(query_ms, 95), 3),
        },
        "search_query_ms": {
            "p50": round(statistics.median(search_ms), 3),
            "p95": round(_percentile(search_ms, 95), 3),
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    return (
        "# scholar-alerts Scale Benchmark\n\n"
        f"Scale: **{report['scale_articles']}** articles across **{report['messages']}** Scholar alert emails (WAL SQLite).\n\n"
        "| Stage | Result |\n"
        "| --- | --- |\n"
        f"| HTML Parse | **{report['parse']['articles_per_sec']} articles/s** ({report['parse']['seconds']}s) |\n"
        f"| Word-Boundary Scoring | **{report['score']['articles_per_sec']} articles/s** ({report['score']['seconds']}s) |\n"
        f"| End-to-End WAL Ingest | **{report['sqlite_wal_ingest']['articles_per_sec']} articles/s** ({report['sqlite_wal_ingest']['seconds']}s) |\n"
        f"| Filtered Backlog Query (50 rows) | p50: **{report['indexed_query_ms']['p50']} ms**, p95: **{report['indexed_query_ms']['p95']} ms** |\n"
        f"| Substring Search Query (50 rows) | p50: **{report['search_query_ms']['p50']} ms**, p95: **{report['search_query_ms']['p95']} ms** |\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run scholar-alerts offline scale benchmark.")
    parser.add_argument("--scale", type=int, default=10000, help="Total synthetic articles to benchmark.")
    parser.add_argument("--output-json", help="Optional JSON report path.")
    parser.add_argument("--output-md", help="Optional Markdown report path.")
    args = parser.parse_args()

    report = run_benchmark(args.scale)
    md = render_markdown(report)
    if args.output_json:
        p = Path(args.output_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.output_md:
        p = Path(args.output_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
