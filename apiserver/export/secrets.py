"""What the export may say about credentials and audit details: an allowlist of credential fields and a scrub.

A credential's secret (a token, an App's private key) is never read into the archive. Audit details are scrubbed
recursively: any value whose key names a secret is replaced by a placeholder.
"""

from typing import Any

from apiserver.export.used import strip_userinfo, strip_userinfo_in_text

REDACTED = "<redacted>"
CREDENTIAL_FIELDS = (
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
)
SENSITIVE_WORDS = ("token", "secret", "password", "key", "assertion", "credential")


def credential_info(access: Any) -> dict:
    """The allowlisted fields of a UserAccess document. The secret is never among them."""
    info = {field: getattr(access, field, None) for field in CREDENTIAL_FIELDS}
    for field in ("host", "path", "api_url"):  # an address a person typed may carry user:password@
        if isinstance(info[field], str):
            info[field] = strip_userinfo_in_text(info[field])
            if "@" in info[field] and "://" not in info[field]:
                info[field] = info[field].rpartition("@")[2]
    return info


def is_sensitive(name: str) -> bool:
    """True when a key names something secret: its lower-case name contains one of SENSITIVE_WORDS."""
    lowered = str(name).lower()
    return any(word in lowered for word in SENSITIVE_WORDS)


def _scrub_value(value: Any) -> Any:
    """A copy of value with every sensitive key redacted, inside dicts and lists; URLs lose their userinfo."""
    if isinstance(value, dict):
        return {key: REDACTED if is_sensitive(key) else _scrub_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item) for item in value]
    if isinstance(value, str):
        return strip_userinfo(value)
    return value


def scrub_audit(detail: dict) -> dict:
    """A copy of an audit detail: sensitive keys (at any depth) replaced by REDACTED, URLs without userinfo."""
    return _scrub_value(detail or {})
