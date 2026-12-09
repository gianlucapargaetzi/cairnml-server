"""Short-lived keys for one dataset's bucket prefix, at one level.

Dataset repositories keep their files in this bucket through DVC, which speaks S3 itself and so needs a key, not a
presigned URL. The server assumes a session policy that covers only the prefix of the dataset asked for, and only the
actions of the level the caller may use: ``read`` lists and reads the dataset's objects, ``read_write`` also writes them.
A key that leaks reaches nothing else, and stops working when it expires.

The caller's level on the dataset decides: ``read`` needs the use level (read), and ``read_write`` the change_content
level (read/write), as bll/access.ACTION_NEEDS sets it.
"""

import json
import re
from datetime import datetime, timezone
from functools import lru_cache

import boto3
from botocore.config import Config

from apiserver.apierrors import errors
from apiserver.bll import repositories as repos
from apiserver.config_repo import config
from apiserver.idp import public_origin, repo_address
from apiserver.idp.secrets import read_secret

BUCKET = "dataset"
LEVELS = ("read", "read_write")
SEGMENT = re.compile(r"[A-Za-z0-9._-]+")
""" one part of owner/name: letters, digits, dot, dash, underscore; never a wildcard or a path step """

READ_ACTIONS = ["s3:GetObject"]
WRITE_ACTIONS = ["s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]


def _valid_segments(path) -> bool:
    """True for owner/name with safe characters only. fullmatch refuses a trailing newline; '.' and '..' are refused
    as segments so that no key can step out of the company prefix."""
    if not isinstance(path, str):
        return False
    match = re.fullmatch(r"([^/]+)/([^/]+)", path)
    if match is None:
        return False
    return all(SEGMENT.fullmatch(part) and part not in (".", "..") for part in match.groups())


def prefix_of(company: str, host: str, path: str) -> str:
    """The bucket path of a dataset, bucket name first: dataset/<company>/@<host>/<owner>/<name>. The host is in it so that
    two hosts with the same owner and name have two prefixes; '@' is not a key character of an owner or a name, so no owner
    can write a name that looks like a host."""
    return f"{BUCKET}/{company}/@{host}/{path}"


def legacy_prefix_of(company: str, path: str) -> str:
    """The bucket path datasets had before the host was in it: dataset/<company>/<owner>/<name>. Every dataset made until then
    is on GitHub and names this prefix in its committed DVC remote, so the keys of a github.com dataset reach it as well."""
    return f"{BUCKET}/{company}/{path}"


def session_policy(prefixes, level: str) -> dict:
    """The session policy for one dataset prefix (``bucket/key/path``), or a list of them, at one level."""
    if level not in LEVELS:
        raise errors.bad_request.ValidationError("the level is read or read_write")
    prefixes = [prefixes] if isinstance(prefixes, str) else list(prefixes)
    parts = [prefix.partition("/") for prefix in prefixes]
    bucket = parts[0][0]
    keys = [key for _bucket, _, key in parts]
    actions = READ_ACTIONS + (WRITE_ACTIONS if level == "read_write" else [])
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": actions,
                "Resource": [f"arn:aws:s3:::{bucket}/{key}/*" for key in keys],
            },
            {
                "Effect": "Allow",
                "Action": ["s3:ListBucket"],
                "Resource": [f"arn:aws:s3:::{bucket}"],
                "Condition": {"StringLike": {"s3:prefix": [pattern for key in keys for pattern in (key, f"{key}/*")]}},
            },
            {
                "Effect": "Allow",
                "Action": ["s3:GetBucketLocation"],
                "Resource": [f"arn:aws:s3:::{bucket}"],
            },
        ],
    }


@lru_cache(maxsize=1)
def _sts():
    """An STS client for the store's internal address. The secret is read when first needed."""
    return boto3.client(
        "sts",
        endpoint_url=config.get("apiserver.storage.endpoint"),
        aws_access_key_id=config.get("apiserver.storage.access_key"),
        aws_secret_access_key=read_secret("s3_secret_key"),
        region_name=config.get("apiserver.storage.region"),
        config=Config(signature_version="v4"),
    )


def _ttl() -> int:
    return int(config.get("apiserver.storage.dataset_credentials_ttl_sec"))


def _target(repository, address) -> tuple:
    """(host, path) of the repository a request names: its full ``address`` in any spelling (it wins), else ``repository``,
    which is owner/name on github.com as old clients write it. The path is exactly owner/name with safe characters."""
    if address:
        parsed = repo_address.parse(address)
        if parsed is None:
            raise errors.bad_request.ValidationError(
                "the address is that of a hosted repository, for example https://github.com/owner/name"
            )
        host, path = parsed.host, parsed.path
    elif repository:
        host, path = "github.com", repository
    else:
        raise errors.bad_request.ValidationError("name the dataset repository by its address")
    if not _valid_segments(path):
        raise errors.bad_request.ValidationError(
            "the repository is owner/name, with letters, digits, dots, dashes and underscores"
        )
    return host, path


def _prefixes(company: str, host: str, path: str) -> list:
    """The prefixes the keys of a repository reach, the one the response names first. A github.com repository also reaches the
    prefix without a host, where every dataset made before the host was in the prefix keeps its files."""
    found = [prefix_of(company, host, path)]
    if host == "github.com":
        found.append(legacy_prefix_of(company, path))
    return found


def _authorize(company: str, user: str, repository, level: str, is_admin: bool, address=None) -> list:
    """The bucket prefixes the keys reach (the first is the dataset's own), when the caller may use the level.

    A kept repository is checked by what the caller holds on it (bll/repositories.level_of): ``read`` needs to see it,
    ``read_write`` to own it (or be the admin). A caller who sees a repository and one who does not get the same answer for a
    missing one, so a hidden dataset does not reveal itself. The repository is found by its address, host included.

    A repository with no record is new: ``read_write`` gets keys under the caller's own company prefix, so that a dataset can be
    created through the CLI before it is listed. ``read`` is refused.
    """
    if level not in LEVELS:
        raise errors.bad_request.ValidationError("the level is read or read_write")
    host, path = _target(repository, address)
    if not SEGMENT.fullmatch(company or ""):
        raise errors.bad_request.ValidationError("the company id is not a valid key segment")
    repo = repos.find(company, f"https://{host}/{path}")
    if repo is None:
        if level == "read":
            raise errors.bad_request.ValidationError("no such dataset")
        return _prefixes(company, host, path)
    held = repos.level_of(company, user, is_admin, repo)
    if held is None:
        raise errors.bad_request.ValidationError("no such dataset")
    if level == "read_write" and held != "collaborator":
        raise errors.forbidden.NoWritePermission("only the owner of a dataset or the admin may write to it")
    return _prefixes(company, repo.host, repo.path)


def dataset_credentials(
    company: str, user: str, repository, level: str, is_admin: bool = False, address=None
) -> dict:
    """Temporary keys for one dataset's prefix at one level, with the public address of the store and the prefix. The dataset is
    named by its ``address``, or by ``repository`` (owner/name on github.com) as old clients do."""
    prefixes = _authorize(company, user, repository, level, is_admin, address)
    prefix = prefixes[0]
    if any(ch in p for p in prefixes for ch in "*?[]"):  # a prefix is a key path: a wildcard in it would widen the policy
        raise errors.bad_request.ValidationError("the dataset prefix is not a plain path")
    ttl = _ttl()
    issued = _sts().assume_role(
        RoleArn="arn:aws:iam::rustfs:role/dataset",
        RoleSessionName="dataset",
        DurationSeconds=ttl,
        Policy=json.dumps(session_policy(prefixes, level)),
    )["Credentials"]
    expires = issued["Expiration"]
    if isinstance(expires, datetime):
        expires = expires.astimezone(timezone.utc).isoformat()
    return {
        "endpoint": public_origin.storage_endpoint(),
        "region": config.get("apiserver.storage.region"),
        "bucket": BUCKET,
        "prefix": prefix,
        "access_key": issued["AccessKeyId"],
        "secret_key": issued["SecretAccessKey"],
        "session_token": issued["SessionToken"],
        "expires_at": expires,
    }
