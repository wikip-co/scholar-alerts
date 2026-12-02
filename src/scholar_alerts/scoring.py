"""Domain-agnostic, config-driven word-boundary relevance scoring."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigurationError
from .models import ParsedArticle, ScoreResult


@dataclass(frozen=True, slots=True)
class TermRule:
    term: str
    weight: int
    pattern: re.Pattern[str]

    @classmethod
    def compile(cls, term: str, weight: int) -> TermRule:
        cleaned = term.strip()
        if not cleaned:
            raise ConfigurationError("Scoring rule term cannot be empty")
        # Word-boundary matching avoids substring bugs like "feed" matching "feedback"
        escaped = re.escape(cleaned).replace(r"\ ", r"\s+")
        pattern = re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
        return cls(term=cleaned, weight=int(weight), pattern=pattern)


@dataclass(frozen=True, slots=True)
class ScoringRules:
    name: str = "neutral"
    selected_threshold: int = 6
    rejected_threshold: int = -3
    author_min_4_weight: int = 0
    author_min_2_weight: int = 0
    author_single_weight: int = 0
    open_access_domains: frozenset[str] = field(default_factory=frozenset)
    positive_rules: tuple[TermRule, ...] = ()
    negative_rules: tuple[TermRule, ...] = ()

    @classmethod
    def neutral(cls) -> ScoringRules:
        """Default domain-agnostic ruleset (score=0, status='review', no hardcoded keywords)."""
        return cls()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScoringRules:
        if not isinstance(data, dict):
            raise ConfigurationError("Scoring rules JSON must be an object")

        author_cfg = data.get("author_weights") or {}
        oa_domains = frozenset(
            str(d).strip().lower().removeprefix("www.")
            for d in (data.get("open_access_domains") or [])
            if str(d).strip()
        )
        pos_rules = tuple(
            TermRule.compile(str(item["term"]), int(item["weight"]))
            for item in (data.get("positive_terms") or [])
        )
        neg_rules = tuple(
            TermRule.compile(str(item["term"]), int(item["weight"]))
            for item in (data.get("negative_terms") or [])
        )
        return cls(
            name=str(data.get("name") or "custom"),
            selected_threshold=int(data.get("selected_threshold", 6)),
            rejected_threshold=int(data.get("rejected_threshold", -3)),
            author_min_4_weight=int(author_cfg.get("min_4", 0)),
            author_min_2_weight=int(author_cfg.get("min_2", 0)),
            author_single_weight=int(author_cfg.get("single", 0)),
            open_access_domains=oa_domains,
            positive_rules=pos_rules,
            negative_rules=neg_rules,
        )

    @classmethod
    def from_file(cls, path: str | Path) -> ScoringRules:
        resolved = Path(path).expanduser()
        if not resolved.is_file():
            raise ConfigurationError(f"Scoring rules file not found: {resolved}")
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigurationError(f"Invalid JSON in rules file {resolved}: {exc}") from exc
        return cls.from_dict(data)

    def is_open_access_host(self, host: str) -> bool:
        cleaned = (host or "").strip().lower().removeprefix("www.")
        if not cleaned or not self.open_access_domains:
            return False
        return any(
            cleaned == domain or cleaned.endswith(f".{domain}")
            for domain in self.open_access_domains
        )

    def score_article(self, article: ParsedArticle) -> ScoreResult:
        text = "\n".join(
            [article.title, article.snippet, article.publication_info]
        )
        score = 0
        reasons: list[str] = []

        for rule in self.positive_rules:
            if rule.pattern.search(text):
                score += rule.weight
                reasons.append(f"+{rule.weight}:{rule.term}")

        for rule in self.negative_rules:
            if rule.pattern.search(text):
                score += rule.weight
                reasons.append(f"{rule.weight}:{rule.term}")

        if article.author_count >= 4 and self.author_min_4_weight:
            score += self.author_min_4_weight
            reasons.append(f"+{self.author_min_4_weight}:authors>=4")
        elif article.author_count >= 2 and self.author_min_2_weight:
            score += self.author_min_2_weight
            reasons.append(f"+{self.author_min_2_weight}:authors>=2")
        elif article.author_count == 1 and self.author_single_weight:
            score += self.author_single_weight
            reasons.append(f"{self.author_single_weight}:single_author")

        if score >= self.selected_threshold:
            status = "selected"
        elif score <= self.rejected_threshold:
            status = "rejected"
        else:
            status = "review"

        return ScoreResult(
            score=score,
            status=status,
            is_open_access=self.is_open_access_host(article.source_host),
            reasons=reasons,
        )
