"""Local .eml file, directory, and .mbox message source for offline ingestion & testing."""

from __future__ import annotations

import email
import email.policy
import hashlib
import mailbox
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from email.message import EmailMessage, Message
from email.utils import parsedate_to_datetime
from pathlib import Path

from ..errors import TransportError
from ..models import RawMessage


def _extract_html_from_email(msg: Message) -> str:
    html_part = ""
    plain_part = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/html" and not html_part:
                html_part = decoded
            elif ctype == "text/plain" and not plain_part:
                plain_part = decoded
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_part = decoded
            else:
                plain_part = decoded
    return html_part or plain_part


def _email_to_raw_message(msg: Message, *, fallback_id: str) -> RawMessage:
    raw_id = str(msg.get("Message-ID") or "").strip().strip("<>")
    message_id = raw_id or fallback_id
    subject = str(msg.get("Subject") or "").strip()
    sender = str(msg.get("From") or "").strip()
    date_header = str(msg.get("Date") or "").strip()
    received_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if date_header:
        try:
            dt = parsedate_to_datetime(date_header)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            received_at = dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    return RawMessage(
        message_id=message_id,
        subject=subject,
        sender=sender,
        received_at=received_at,
        html_body=_extract_html_from_email(msg),
    )


class EmlMessageSource:
    """Read Scholar alert emails from a single .eml file, directory of .eml files, or .mbox."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()

    def iter_messages(
        self,
        *,
        existing_ids: set[str] | None = None,
        max_messages: int | None = None,
    ) -> Iterator[RawMessage]:
        if not self.path.exists():
            raise TransportError(f"Email path not found: {self.path}")
        seen = existing_ids or set()
        yielded = 0

        if self.path.is_file() and self.path.suffix.lower() == ".mbox":
            with closing(mailbox.mbox(str(self.path))) as mbox:
                for idx, msg in enumerate(mbox):
                    fallback = f"mbox:{self.path.name}:{idx}"
                    raw_msg = _email_to_raw_message(msg, fallback_id=fallback)
                    if raw_msg.message_id in seen:
                        continue
                    yield raw_msg
                    yielded += 1
                    if max_messages is not None and yielded >= max_messages:
                        return
            return

        files = (
            sorted(p for p in self.path.rglob("*.eml") if p.is_file())
            if self.path.is_dir()
            else [self.path]
        )
        for eml_file in files:
            raw_bytes = eml_file.read_bytes()
            parsed: EmailMessage = email.message_from_bytes(
                raw_bytes, policy=email.policy.default
            )
            fallback = "eml:" + hashlib.sha256(raw_bytes).hexdigest()[:24]
            raw_msg = _email_to_raw_message(parsed, fallback_id=fallback)
            if raw_msg.message_id in seen:
                continue
            yield raw_msg
            yielded += 1
            if max_messages is not None and yielded >= max_messages:
                return
