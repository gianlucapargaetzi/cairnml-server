"""Helpers over what a run used: its datasets, its repository reference, and userinfo in URLs."""

import re

DATASET_FIELDS = ("kind", "repo", "commit", "content_hash", "storage", "id", "reference")
_USERINFO = re.compile(r"^((?:https?|ssh)://)[^/]*@")
_HTTP_LIKE = re.compile(r"^(?:https?|ssh)://(?:[^/@]*@)?(?P<host>[^/]+)/(?P<owner>[^/]+)/(?P<repo>[^/]+)$")
_SCP_LIKE = re.compile(r"^[^@/:]+@(?P<host>[^:/]+):(?P<owner>[^/]+)/(?P<repo>[^/]+)$")


def datasets_used(hyperparams: dict) -> list[dict]:
    """The datasets of the Datasets section, one dict per alias sorted by alias; missing keys are empty strings.

    Items are named <alias>/<key>, split on the last slash; the key is one of DATASET_FIELDS and the value is the
    item's value. Other keys are ignored.
    """
    section = hyperparams.get("Datasets") or {}
    found: dict[str, dict] = {}
    for name, item in section.items():
        alias, _, key = name.rpartition("/")
        if not alias or key not in DATASET_FIELDS:
            continue
        entry = found.setdefault(alias, {"alias": alias, **{field: "" for field in DATASET_FIELDS}})
        value = item.get("value", "") if isinstance(item, dict) else item
        entry[key] = "" if value is None else str(value)
    return [found[alias] for alias in sorted(found)]


def strip_userinfo(url: str) -> str:
    """The URL without user:password@ (or user@) for http, https and ssh; scp-style git@host:path is unchanged."""
    return _USERINFO.sub(r"\1", url, count=1)


_USERINFO_IN_TEXT = re.compile(r"((?:https?|ssh)://)[^/\s@]*@")


def strip_userinfo_in_text(text: str) -> str:
    """The text with ``user:password@`` removed from every http, https and ssh URL inside it."""
    return _USERINFO_IN_TEXT.sub(r"\1", text)


def repository_reference(url: str) -> dict | None:
    """host, owner and repo of an https, ssh:// or scp-style repository URL, or None for any other form."""
    stripped = strip_userinfo(url)
    match = _HTTP_LIKE.match(stripped) or _SCP_LIKE.match(stripped)
    if match is None:
        return None
    repo = match.group("repo")
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    if not repo:
        return None
    return {"host": match.group("host"), "owner": match.group("owner"), "repo": repo}
