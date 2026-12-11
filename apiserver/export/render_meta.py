"""users.yaml, repositories.yaml and audit.jsonl of the export. Nothing here reads a secret or runs git."""

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable

import yaml

from apiserver.database.model.audit import AuditEvent
from apiserver.database.model.auth import AuthUser
from apiserver.database.model.project import Project
from apiserver.database.model.repository import Assignment, Repository
from apiserver.database.model.user import UserProfile
from apiserver.database.model.user_access import UserAccess
from apiserver.export.report import ExportReport
from apiserver.export.secrets import credential_info, scrub_audit
from apiserver.export.sinks import Sink
from apiserver.export.used import datasets_used, strip_userinfo
from apiserver.idp.repo_address import key_of


def _dump(obj: Any) -> bytes:
    """The object as YAML in UTF-8, keys in the order written."""
    return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True).encode("utf-8")


def _iso(value: datetime | None) -> str | None:
    """An ISO-8601 UTC string; a naive datetime is UTC, as the server stores them."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _get(obj: Any, name: str) -> Any:
    """A field of a document, an embedded document, or a plain mapping."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _address(value: str) -> str:
    """A dataset's repository as recorded: owner/name is a GitHub repository, anything else is an address."""
    if value.count("/") == 1 and " " not in value and ":" not in value:
        return f"https://github.com/{value}"
    return value


def _plain_params(task: Any) -> dict:
    """The run's parameters as {section: {name: {"value": value}}}, the shape used.datasets_used reads."""
    params: dict = {}
    for section, items in (_get(task, "hyperparams") or {}).items():
        params[section] = {name: {"value": _get(item, "value")} for name, item in (items or {}).items()}
    return params


def write_users(sink: Sink, company: str, report: ExportReport) -> None:
    """users.yaml: id, name, email and role of every user of the company, with the given and family names when a
    profile exists. Credentials and password data are never written."""
    profiles = {p.id: p for p in UserProfile.objects(company=company)}
    entries = []
    for user in AuthUser.objects(company=company).order_by("id"):
        entry = {"id": user.id, "name": user.name, "email": user.email, "role": user.role}
        profile = profiles.get(user.id)
        if profile is not None:
            entry["given_name"] = profile.given_name
            entry["family_name"] = profile.family_name
        entries.append(entry)
    sink.put_bytes("users.yaml", _dump(entries))
    report.count("users", len(entries))


def _usage(company: str, tasks: Iterable[Any]) -> tuple[dict, dict]:
    """(project names, commits) per repository key, from the runs: the code repository and the dataset repositories."""
    names = {p.id: p.name for p in Project.objects(company=company).only("id", "name")}
    projects: dict[str, set] = defaultdict(set)
    commits: dict[str, set] = defaultdict(set)
    for task in tasks:
        project = names.get(_get(task, "project"), _get(task, "project")) or ""
        script = _get(task, "script")
        code_url = strip_userinfo(_get(script, "repository") or "")
        code_key = key_of(code_url) if code_url else None
        if code_key:
            projects[code_key].add(project)
            version = _get(script, "version_num") or ""
            if version:
                commits[code_key].add(version)
        for dataset in datasets_used(_plain_params(task)):
            if not dataset["repo"]:
                continue
            key = key_of(_address(dataset["repo"]))
            if key:
                projects[key].add(project)
                if dataset["commit"]:
                    commits[key].add(dataset["commit"])
    return projects, commits


def write_repositories(sink: Sink, company: str, tasks: Iterable[Any], report: ExportReport) -> None:
    """repositories.yaml: each repository with its fields, the credential assignments (names only), the projects
    whose runs used it and the commits seen in those runs. ``tasks`` are Task documents, or objects with the same
    script and hyperparams fields."""
    projects, commits = _usage(company, tasks)
    accesses = {a.id: a for a in UserAccess.objects(company=company)}
    assignments: dict[str, list] = defaultdict(list)
    for assignment in Assignment.objects(company=company):
        access = accesses.get(assignment.credential) if assignment.credential else None
        assignments[assignment.repository].append(
            {
                "user": assignment.user,
                "none_needed": bool(assignment.none_needed),
                "credential": credential_info(access) if access is not None else None,
            }
        )
    entries = []
    for repo in Repository.objects(company=company).order_by("key"):
        entries.append(
            {
                "id": repo.id,
                "host": repo.host,
                "path": repo.path,
                "name": repo.name,
                "reference": repo.reference,
                "roles": list(repo.roles),
                "owner": repo.owner,
                "state": repo.state,
                "credentials": assignments.get(repo.id, []),
                "projects": sorted(projects.get(repo.key, set()) - {""}),
                "commits": sorted(commits.get(repo.key, set())),
            }
        )
    sink.put_bytes("repositories.yaml", _dump(entries))
    report.count("repositories", len(entries))


def write_audit(sink: Sink, company: str, report: ExportReport) -> None:
    """audit.jsonl: one scrubbed event per line, oldest first, with ISO-8601 UTC times."""
    lines = []
    for event in AuditEvent.objects(company=company).order_by("ts"):
        record = {
            "ts": _iso(event.ts),
            "actor": event.actor,
            "action": event.action,
            "detail": scrub_audit(event.detail or {}),
            "ip": event.ip,
            "company": event.company,
        }
        lines.append(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    sink.put_bytes("audit.jsonl", "".join(lines).encode("utf-8"))
    report.count("audit_events", len(lines))
