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


def test_gws_rejects_non_positive_days_back() -> None:
    import pytest

    from scholar_alerts.errors import InvalidArgumentError

    for bad in (0, -1, -30):
        with pytest.raises(InvalidArgumentError, match="days-back"):
            GwsGmailSource(days_back=bad)


def test_gws_fallback_honors_env_file_config(tmp_path: Path, monkeypatch) -> None:
    from scholar_alerts.config import AlertsConfig
    from scholar_alerts.errors import TransportError

    monkeypatch.delenv("SCHOLAR_ALERTS_GWS_FALLBACK", raising=False)
    env_file = tmp_path / "alerts.env"
    env_file.write_text("SCHOLAR_ALERTS_GWS_FALLBACK=dotenv-vault-wrapper\n", encoding="utf-8")

    cfg = AlertsConfig.from_env(env_file=env_file, environ={})
    assert cfg.gws_fallback == "dotenv-vault-wrapper"

    source = GwsGmailSource(gws_bin=cfg.gws_bin, gws_fallback=cfg.gws_fallback)
    error = TransportError("auth needed", code="gws_auth_required")
    with patch("scholar_alerts.transport.gws.run_gws_json", side_effect=[error, {}]) as run:
        assert list(source.iter_messages()) == []
        assert run.call_args_list[-1].args[0] == "dotenv-vault-wrapper"


def test_gws_get_message_keeps_compact_metadata_without_body_blobs() -> None:
    fake_payload = {
        "id": "m99",
        "threadId": "t99",
        "labelIds": ["INBOX", "UNREAD"],
        "internalDate": "1796119200000",
        "snippet": "Study snippet",
        "payload": {
            "headers": [
                {"name": "Subject", "value": "Berberine - new results"},
                {"name": "From", "value": "scholaralerts-noreply@google.com"},
            ],
            "mimeType": "text/html",
            "body": {"data": _b64u("<html><body><h3>Title</h3></body></html>")},
        },
    }
    source = GwsGmailSource()
    with patch("scholar_alerts.transport.gws.run_gws_json", return_value=fake_payload):
        msg = source.get_message("m99")
    assert msg.raw_metadata["id"] == "m99"
    assert msg.raw_metadata["threadId"] == "t99"
    assert msg.raw_metadata["labelIds"] == ["INBOX", "UNREAD"]
    assert msg.raw_metadata["internalDate"] == "1796119200000"
    assert msg.raw_metadata["snippet"] == "Study snippet"
    assert len(msg.raw_metadata["headers"]) == 2
    assert "body" not in msg.raw_metadata
    assert "payload" not in msg.raw_metadata


def test_eml_source_closes_mbox_on_early_stop(tmp_path: Path) -> None:
    import email.message
    import mailbox

    mbox_path = tmp_path / "alerts.mbox"
    mb = mailbox.mbox(str(mbox_path))
    for i in range(3):
        m = email.message.EmailMessage()
        m["Message-ID"] = f"<mbox-{i}@google.com>"
        m["Subject"] = f"Topic {i} - new results"
        m["From"] = "scholaralerts-noreply@google.com"
        m.set_content("<p>Body</p>", subtype="html")
        mb.add(m)
    mb.close()

    closed = False
    orig_close = mailbox.mbox.close

    def tracking_close(self):
        nonlocal closed
        closed = True
        return orig_close(self)

    with patch.object(mailbox.mbox, "close", tracking_close):
        msgs = list(EmlMessageSource(mbox_path).iter_messages(max_messages=1))
    assert len(msgs) == 1
    assert closed is True
