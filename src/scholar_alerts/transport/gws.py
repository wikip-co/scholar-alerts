"""Google Workspace CLI (`gws`) Gmail transport with pagination and recursive MIME decoding."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ..config import DEFAULT_GMAIL_QUERY
from ..errors import InvalidArgumentError, TransportError
from ..models import RawMessage


def decode_base64url(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")


def extract_html_from_gmail_payload(payload: dict[str, Any] | None) -> str:
    """Recursively locate the best text/html (fallback: text/plain) body in a Gmail MIME payload."""
    if not isinstance(payload, dict):
        return ""

    mime_type = str(payload.get("mimeType") or "").lower()
    body_data = str((payload.get("body") or {}).get("data") or "")

    if mime_type == "text/html" and body_data:
        return decode_base64url(body_data)

    plain_fallback = ""
    if mime_type == "text/plain" and body_data:
        plain_fallback = decode_base64url(body_data)

    for part in payload.get("parts") or []:
        if not isinstance(part, dict):
            continue
        html = extract_html_from_gmail_payload(part)
        if html:
            # Prefer genuine HTML over plain fallback
            if "<" in html and ">" in html:
                return html
            if not plain_fallback:
                plain_fallback = html

    return plain_fallback


def _header_map(payload: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in payload.get("headers") or []:
        if isinstance(item, dict) and item.get("name"):
            headers[str(item["name"]).lower()] = str(item.get("value") or "")
    return headers


def _iso_from_internal_date(raw_ms: Any) -> str:
    try:
        ms = int(raw_ms)
        return datetime.fromtimestamp(ms / 1000.0, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_gws_json(
    gws_bin: str,
    args: list[str],
    *,
    timeout: float = 60.0,
) -> dict[str, Any]:
    binary = shutil.which(gws_bin)
    if not binary:
        raise TransportError(f"gws CLI not found on PATH ({gws_bin!r})")
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TransportError(f"gws command timed out: {' '.join(args[:4])}") from exc

    stdout = (proc.stdout or "").strip()
    if proc.returncode != 0:
        detail = (proc.stderr + stdout).lower()
        code = "gws_failed"
        if any(k in detail for k in ("invalid_grant", "unauthenticated", "401", "auth login", "no credentials")):
            code = "gws_auth_required"
        elif "403" in detail or "insufficient" in detail:
            code = "gws_permission_denied"
        elif "429" in detail:
            code = "gws_rate_limited"
        raise TransportError(f"gws failed (exit {proc.returncode})", code=code)
    if not stdout:
        return {}
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise TransportError("gws returned non-JSON output") from exc
    if not isinstance(data, dict):
        raise TransportError("gws returned unexpected JSON root type")
    return data


class GwsGmailSource:
    """Fetch Google Scholar alert messages from Gmail via the `gws` CLI."""

    def __init__(
        self,
        *,
        gws_bin: str = "gws",
        gws_fallback: str | None = None,
        query: str = DEFAULT_GMAIL_QUERY,
        days_back: int | None = None,
        timeout: float = 60.0,
    ) -> None:
        if days_back is not None and days_back <= 0:
            raise InvalidArgumentError("--days-back must be a positive integer (>= 1)")
        self.gws_bin = gws_bin
        self.gws_fallback = gws_fallback
        self.query = query
        self.days_back = days_back
        self.timeout = timeout

    def _effective_query(self) -> str:
        if self.days_back is not None:
            return f"{self.query} newer_than:{self.days_back}d"
        return self.query

    def list_message_ids(
        self, *, max_messages: int | None = None, existing_ids: set[str] | None = None
    ) -> list[str]:
        # Limit new message bodies, so repeated bounded syncs can drain the backlog.
        seen = set(existing_ids or ())
        tokens: set[str] = set()
        ids: list[str] = []
        page_token: str | None = None
        query = self._effective_query()

        while True:
            page_size = 100
            if max_messages is not None:
                remaining = max_messages - len(ids)
                if remaining <= 0:
                    break
                if not existing_ids:
                    page_size = min(100, remaining)

            params: dict[str, Any] = {"userId": "me", "q": query, "maxResults": page_size}
            if page_token:
                params["pageToken"] = page_token

            data = run_gws_json(
                self.gws_bin,
                ["gmail", "users", "messages", "list", "--params", json.dumps(params)],
                timeout=self.timeout,
            )
            for item in data.get("messages") or []:
                msg_id = str((item or {}).get("id") or "").strip()
                if msg_id and msg_id not in seen:
                    seen.add(msg_id)
                    ids.append(msg_id)
            page_token = data.get("nextPageToken")
            if not page_token or (max_messages is not None and len(ids) >= max_messages):
                break
            if page_token in tokens:
                raise TransportError("Gmail repeated a page token", code="gws_pagination")
            tokens.add(page_token)

        return ids[:max_messages] if max_messages is not None else ids

    def get_message(self, message_id: str) -> RawMessage:
        params = {"userId": "me", "id": message_id, "format": "full"}
        data = run_gws_json(
            self.gws_bin,
            ["gmail", "users", "messages", "get", "--params", json.dumps(params)],
            timeout=self.timeout,
        )
        payload = data.get("payload") or {}
        headers = _header_map(payload)
        compact_headers = [
            {"name": str(h.get("name") or ""), "value": str(h.get("value") or "")}
            for h in (payload.get("headers") or [])
            if isinstance(h, dict) and h.get("name")
        ]
        return RawMessage(
            message_id=str(data.get("id") or message_id),
            thread_id=str(data.get("threadId") or ""),
            subject=headers.get("subject", ""),
            sender=headers.get("from", ""),
            received_at=_iso_from_internal_date(data.get("internalDate")),
            html_body=extract_html_from_gmail_payload(payload),
            raw_metadata={
                "id": str(data.get("id") or message_id),
                "threadId": str(data.get("threadId") or ""),
                "labelIds": list(data.get("labelIds") or []),
                "internalDate": str(data.get("internalDate") or ""),
                "snippet": str(data.get("snippet") or ""),
                "headers": compact_headers,
            },
        )

    def iter_messages(
        self,
        *,
        existing_ids: set[str] | None = None,
        max_messages: int | None = None,
    ) -> Iterator[RawMessage]:
        seen = existing_ids or set()
        try:
            ids = self.list_message_ids(max_messages=max_messages, existing_ids=seen)
        except TransportError as exc:
            # Explicit opt-in, only before any messages are read. Never mix accounts mid-sync.
            fallback = (
                self.gws_fallback
                if self.gws_fallback is not None and self.gws_fallback != ""
                else os.environ.get("SCHOLAR_ALERTS_GWS_FALLBACK", "")
            )
            if exc.code != "gws_auth_required" or not fallback or fallback == self.gws_bin:
                raise
            self.gws_bin = fallback
            ids = self.list_message_ids(max_messages=max_messages, existing_ids=seen)
        for msg_id in ids:
            yield self.get_message(msg_id)
