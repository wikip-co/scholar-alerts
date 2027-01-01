from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigurationError

DEFAULT_GMAIL_QUERY = (
    "(from:scholaralerts-noreply@google.com OR from:scholar-alerts.bounces.google.com)"
)


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_dotenv_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        normalized_key = key.strip()
        if normalized_key:
            values[normalized_key] = _strip_quotes(value.strip())
    return values


@dataclass(frozen=True, slots=True)
class AlertsConfig:
    db_path: Path = Path("./scholar-alerts.db")
    rules_path: Path | None = None
    gws_bin: str = "gws"
    gws_fallback: str = ""
    gmail_query: str = DEFAULT_GMAIL_QUERY

    @classmethod
    def from_env(
        cls,
        *,
        env_file: str | Path | None = None,
        environ: Mapping[str, str] | None = None,
        load_cwd_dotenv: bool = True,
    ) -> AlertsConfig:
        merged: dict[str, str] = {}
        if env_file is not None:
            path = Path(env_file).expanduser()
            if not path.is_file():
                raise ConfigurationError(f"Environment file not found: {path}")
            merged.update(parse_dotenv_text(path.read_text(encoding="utf-8")))
        elif load_cwd_dotenv:
            cwd_env = Path.cwd() / ".env"
            if cwd_env.is_file():
                merged.update(parse_dotenv_text(cwd_env.read_text(encoding="utf-8")))

        source_env = environ if environ is not None else os.environ
        merged.update(source_env)

        db_raw = merged.get("SCHOLAR_ALERTS_DB", "").strip() or "./scholar-alerts.db"
        rules_raw = merged.get("SCHOLAR_ALERTS_RULES", "").strip()
        return cls(
            db_path=Path(db_raw).expanduser(),
            rules_path=Path(rules_raw).expanduser() if rules_raw else None,
            gws_bin=merged.get("GWS_BIN", "").strip() or "gws",
            gws_fallback=merged.get("SCHOLAR_ALERTS_GWS_FALLBACK", "").strip(),
            gmail_query=merged.get("SCHOLAR_ALERTS_QUERY", "").strip() or DEFAULT_GMAIL_QUERY,
        )
