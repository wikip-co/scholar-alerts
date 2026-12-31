from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import patch

from scholar_alerts.transport.eml import EmlMessageSource
from scholar_alerts.transport.gws import (
    GwsGmailSource,
    extract_html_from_gmail_payload,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _b64u(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def test_extract_html_from_nested_multipart_gmail_payload() -> None:
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            {
                "mimeType": "multipart/alternative",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64u("plain text")}},
                    {"mimeType": "text/html", "body": {"data": _b64u("<html><body><h3>Alert</h3></body></html>")}},
                ],
            }
        ],
    }
    assert extract_html_from_gmail_payload(payload) == "<html><body><h3>Alert</h3></body></html>"


def test_gws_source_paginates_and_skips_existing() -> None:
    def fake_gws(gws_bin: str, args: list[str], *, timeout: float = 60.0):
        action = args[3]
        if action == "list":
            if "page2" not in args[5]:
                return {"messages": [{"id": "m1"}, {"id": "m2"}], "nextPageToken": "page2"}
            return {"messages": [{"id": "m3"}]}
        if action == "get":
            msg_id = "m2" if '"m2"' in args[5] else "m3"
            return {
                "id": msg_id,
                "threadId": f"t-{msg_id}",
                "internalDate": "1796119200000",
                "payload": {
                    "headers": [
                        {"name": "Subject", "value": f"Topic {msg_id} - new results"},
                        {"name": "From", "value": "scholaralerts-noreply@google.com"},
                    ],
                    "mimeType": "text/html",
                    "body": {"data": _b64u("<html><body></body></html>")},
                },
            }
        raise AssertionError(f"Unexpected args: {args}")

    source = GwsGmailSource(days_back=7)
    with patch("scholar_alerts.transport.gws.run_gws_json", side_effect=fake_gws):
        msgs = list(source.iter_messages(existing_ids={"m1"}, max_messages=10))

    assert [m.message_id for m in msgs] == ["m2", "m3"]
    assert msgs[0].subject == "Topic m2 - new results"


def test_eml_message_source_reads_eml_fixture() -> None:
    source = EmlMessageSource(FIXTURES / "sample_alert.eml")
    msgs = list(source.iter_messages())
    assert len(msgs) == 1
    assert msgs[0].message_id == "curcumin-alert-001@google.com"
    assert msgs[0].subject == "Curcumin - new results"
    assert "PMC9988776" in msgs[0].html_body


def test_vault_fallback_is_explicit_and_auth_only(monkeypatch):
    import pytest

    from scholar_alerts.errors import TransportError
    monkeypatch.setenv("SCHOLAR_ALERTS_GWS_FALLBACK", "vault-wrapper")
    for code in ("gws_auth_required", "gws_rate_limited", "gws_permission_denied"):
        source = GwsGmailSource()
        error = TransportError("unavailable", code=code)
        with patch("scholar_alerts.transport.gws.run_gws_json", side_effect=[error, {}]) as run:
            if code == "gws_auth_required":
                assert list(source.iter_messages()) == []
                assert run.call_args_list[-1].args[0] == "vault-wrapper"
            else:
                with pytest.raises(TransportError):
                    list(source.iter_messages())
                assert run.call_count == 1


def test_sync_cap_only_counts_new_distinct_ids():
    source = GwsGmailSource(days_back=7)
    pages = [
        {"messages": [{"id": "old"}], "nextPageToken": "a"},
        {"messages": [{"id": "new"}, {"id": "new"}], "nextPageToken": "b"},
        {"messages": [{"id": "last"}, {"id": "extra"}]},
    ]
    known = {"old"}
    with patch("scholar_alerts.transport.gws.run_gws_json", side_effect=pages):
        result = source.list_message_ids(max_messages=2, existing_ids=known)
    assert result == ["new", "last"]
    assert known == {"old"}


def test_sync_rejects_gmail_pagination_cycles():
    import pytest

    from scholar_alerts.errors import TransportError

    source = GwsGmailSource()
    with (
        patch("scholar_alerts.transport.gws.run_gws_json", return_value={"nextPageToken": "a"}),
        pytest.raises(TransportError, match="repeated"),
    ):
        source.list_message_ids(max_messages=5)
