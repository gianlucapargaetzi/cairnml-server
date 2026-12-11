"""Allowlisted credential data and the recursive scrub of audit details (secrets.py)."""

from datetime import datetime

from apiserver.database.model.user_access import UserAccess
from apiserver.export.secrets import credential_info, scrub_audit

CREDENTIAL_KEYS = {
    "id",
    "user",
    "scope",
    "kind",
    "label",
    "host",
    "path",
    "app_id",
    "api_url",
    "username",
    "created",
    "updated",
    "last_state",
}


def _access(**extra) -> UserAccess:
    fields = dict(
        id="cred-1",
        company="c-secrets",
        user="u-1",
        scope="user",
        kind="token",
        label="my token",
        host="github.com",
        path="",
        secret="SENTINEL-xyz",
        created=datetime(2026, 11, 1, 10, 0, 0),
        updated=datetime(2026, 11, 2, 10, 0, 0),
        last_state="ok",
        last_message="SENTINEL-message",
    )
    fields.update(extra)
    return UserAccess(**fields)


def test_credential_info_has_exactly_the_allowlisted_keys_and_no_secret():
    info = credential_info(_access())
    assert set(info) == CREDENTIAL_KEYS
    assert info["label"] == "my token"
    assert info["last_state"] == "ok"
    assert "SENTINEL-xyz" not in repr(info)
    assert "SENTINEL-message" not in repr(info)


def test_credential_info_of_an_app_keeps_its_app_id_and_never_its_key():
    info = credential_info(_access(kind="app", app_id="42", api_url="https://ghe.example/api", secret="PEM-BODY"))
    assert info["kind"] == "app"
    assert info["app_id"] == "42"
    assert info["api_url"] == "https://ghe.example/api"
    assert "PEM-BODY" not in repr(info)


def test_scrub_audit_redacts_nested_keys_and_keeps_other_values():
    detail = {
        "name": "keep me",
        "value": 3,
        "Api_Key": "k-1",
        "nested": {"PASSWORD": "p-1", "id": "n-1", "deeper": {"Token": "t-1", "ok": True}},
        "items": [{"Secret": "s-1", "id": "i-1"}, {"id": "i-2"}, "plain text", 7],
        "credential": {"anything": "x"},
        "assertion": "a-1",
    }
    scrubbed = scrub_audit(detail)
    assert scrubbed == {
        "name": "keep me",
        "value": 3,
        "Api_Key": "<redacted>",
        "nested": {"PASSWORD": "<redacted>", "id": "n-1", "deeper": {"Token": "<redacted>", "ok": True}},
        "items": [{"Secret": "<redacted>", "id": "i-1"}, {"id": "i-2"}, "plain text", 7],
        "credential": "<redacted>",
        "assertion": "<redacted>",
    }


def test_scrub_audit_does_not_change_its_input():
    detail = {"token": "t-1", "nested": {"password": "p-1"}}
    scrub_audit(detail)
    assert detail == {"token": "t-1", "nested": {"password": "p-1"}}


def test_credential_info_never_carries_userinfo_in_an_address():
    info = credential_info(
        _access(kind="app", app_id="1", api_url="https://bot:tok-SECRET@ghe.example/api/v3", host="u:p-SECRET@h")
    )
    assert "SECRET" not in repr(info)
    assert info["api_url"] == "https://ghe.example/api/v3"
