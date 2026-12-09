"""Company Git tokens (username and secret for a Git host), stored encrypted in the backend database as company credentials.

The encryption key is the secret git_credentials_key in the secrets directory: never the database, never the
repository. Credentials are write-only: the API can set, replace, delete and list them, but no call returns a secret.
A token is used only when it is assigned to a repository (bll/repository_access): its host and path are a label for what it is
for, never a rule that picks it. A secret is decrypted only to answer a token request for one repository, and is never logged.
"""

import base64
import hashlib
import re
import uuid
from datetime import datetime

from cryptography.fernet import Fernet, InvalidToken

from apiserver.apierrors import errors
from apiserver.database.model.user_access import UserAccess
from apiserver.idp.audit import record as audit
from apiserver.idp.secrets import SecretMissing, read_secret

KEY_SECRET = "git_credentials_key"
_HOST = re.compile(r"^[a-z0-9.-]+(:[0-9]+)?$")
_BAD_PATH_CHARS = re.compile(r"[\s?#@\\]")


def key_material() -> str:
    """The secret the encryption key is derived from. Refused when it is missing or empty."""
    try:
        value = read_secret(KEY_SECRET)
    except SecretMissing:
        value = ""
    if not value:
        raise errors.server_error.ConfigError(
            reason=f"the secret {KEY_SECRET} is missing from the secrets directory: Git credentials cannot be "
            "stored or used without it"
        )
    return value


def fernet_for(material: str) -> Fernet:
    """The cipher for a key secret. The secret is random (openssl rand), so one SHA-256 turns it into the 32-byte key
    Fernet needs. Fernet encrypts (AES-128-CBC) and authenticates (HMAC-SHA256) every value."""
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(material.encode("utf-8")).digest()))


def encrypt(value: str, material: str) -> str:
    return fernet_for(material).encrypt(value.encode("utf-8")).decode("ascii")


class CredentialUnreadable(Exception):
    """A stored secret does not decrypt with the key on this server. Never carries the value."""


def decrypt(token: str, material: str) -> str:
    try:
        return fernet_for(material).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError):
        raise CredentialUnreadable() from None


def normalise_host(host: str) -> str:
    value = (host or "").strip().lower()
    if not _HOST.match(value):
        raise errors.bad_request.ValidationError(
            "host must be a host name, optionally with a port, such as gitlab.example.com"
        )
    return value


def normalise_path(path: str) -> str:
    value = (path or "").strip().strip("/").lower()
    if value:
        segments = value.split("/")
        if any(segment in ("", ".", "..") or _BAD_PATH_CHARS.search(segment) for segment in segments):
            raise errors.bad_request.ValidationError("path must be a plain path prefix, such as team/ or team/project")
    return value


def _view(entry) -> dict:
    """What the API may say about a stored credential: never the secret."""
    return {
        "host": entry.host,
        "path": entry.path,
        "username": entry.username,
        "updated": entry.updated.isoformat() if entry.updated else None,
    }


# A company Git credential is a company-wide access of kind "token" (see database/model/user_access): one store for all
# accesses. The owner field of such an entry is the company, so no user owns it.
COMPANY_OWNER = "company"


def _company_tokens(company: str, host: str = None):
    query = dict(company=company, scope="company", kind="token")
    if host is not None:
        query["host"] = host
    return UserAccess.objects(**query)


def set_credential(company: str, host: str, path: str, username: str, secret: str, actor: str) -> dict:
    host, path = normalise_host(host), normalise_path(path)
    if not username or not secret:
        raise errors.bad_request.ValidationError("username and secret are required")
    encrypted = encrypt(secret, key_material())
    now = datetime.utcnow()
    entry = _company_tokens(company, host).filter(path=path).first()
    if entry is None:
        entry = UserAccess(
            id=uuid.uuid4().hex,
            company=company,
            user=COMPANY_OWNER,
            scope="company",
            kind="token",
            host=host,
            path=path,
            created=now,
        )
    entry.label = f"{username}@{host}" + (f"/{path}" if path else "")
    entry.username = username
    entry.secret = encrypted
    entry.updated = now
    entry.save()
    audit(actor, "git_credential.set", company=company, host=host, path=path)
    return _view(entry)


def delete_credential(company: str, host: str, path: str, actor: str) -> int:
    host, path = normalise_host(host), normalise_path(path)
    deleted = _company_tokens(company, host).filter(path=path).delete()
    if deleted:
        audit(actor, "git_credential.deleted", company=company, host=host, path=path)
    return deleted


def list_credentials(company: str) -> list:
    return [_view(entry) for entry in _company_tokens(company).order_by("host", "path")]
