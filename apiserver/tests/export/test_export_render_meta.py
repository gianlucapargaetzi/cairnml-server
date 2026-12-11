"""users.yaml, repositories.yaml and audit.jsonl of the export, and that no secret reaches any written byte."""

import json
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from apiserver.database.model.audit import AuditEvent
from apiserver.database.model.auth import AuthUser, Credentials
from apiserver.database.model.project import Project
from apiserver.database.model.repository import Assignment, Repository
from apiserver.database.model.task.task import ParamsItem, Script, Task
from apiserver.database.model.user import UserProfile
from apiserver.database.model.user_access import UserAccess
from apiserver.export import layout
from apiserver.export.render_meta import write_audit, write_repositories, write_users
from apiserver.export.report import ExportReport
from apiserver.export.sinks import DirectorySink
from apiserver.tests.db import ensure_db
from apiserver.tests.export_support import new_id

ensure_db()

SENTINELS = ("SENTINEL-xyz", "KEY-SENTINEL-abc", "SECRET-SENTINEL-def", "hunter2", "SENTINEL-audit")
MODELS = (AuthUser, UserProfile, UserAccess, Repository, Assignment, Project, AuditEvent)


@pytest.fixture
def company():
    company_id = f"c-meta-{new_id()}"
    yield company_id
    for model in MODELS:
        model.objects(company=company_id).delete()


def _user(company: str, name: str, role: str = "user", **extra) -> AuthUser:
    user = AuthUser(
        id=new_id(),
        name=name,
        email=f"{name}-{new_id()}@example.test",
        role=role,
        company=company,
        created=datetime(2026, 10, 1, 9, 0, 0),
        **extra,
    )
    user.save()
    return user


def _tree(root: Path) -> dict[str, bytes]:
    """Every regular file under root, by its path relative to root."""
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _everything(company: str, root: Path) -> dict[str, bytes]:
    """Write users, repositories and audit of the company with a sink, and return every written file."""
    tasks = list(Task.objects(company=company))
    sink = DirectorySink(root)
    report = ExportReport()
    write_users(sink, company, report)
    write_repositories(sink, company, tasks, report)
    write_audit(sink, company, report)
    sink.close()
    return _tree(root)


def _make_task(company: str, project: str, repository: str, version: str, hyperparams: dict | None = None) -> Task:
    return Task(
        id=new_id(),
        company=company,
        user="u-run",
        name="train",
        type="training",
        created=datetime(2026, 10, 2, 9, 0, 0),
        status="completed",
        project=project,
        script=Script(repository=repository, version_num=version),
        hyperparams=hyperparams or {},
    )


def test_users_yaml_has_exactly_the_four_keys_and_the_stored_values(company, tmp_path):
    plain = _user(company, "plain", role="admin")
    named = _user(company, "named")
    UserProfile(
        id=named.id, company=company, name="named", given_name="Ada", family_name="Lovelace", created=datetime.utcnow()
    ).save()
    report = ExportReport()
    sink = DirectorySink(tmp_path / "out")
    write_users(sink, company, report)
    sink.close()

    users = {u["id"]: u for u in yaml.safe_load((tmp_path / "out" / "users.yaml").read_bytes())}
    assert set(users) == {plain.id, named.id}
    assert users[plain.id] == {"id": plain.id, "name": "plain", "email": plain.email, "role": "admin"}
    assert users[named.id] == {
        "id": named.id,
        "name": "named",
        "email": named.email,
        "role": "user",
        "given_name": "Ada",
        "family_name": "Lovelace",
    }
    assert report.to_dict()["counts"]["users"] == 2


def test_no_secret_reaches_any_written_byte(company, tmp_path):
    user = _user(
        company,
        "owner",
        credentials=[Credentials(key="KEY-SENTINEL-abc", secret="SECRET-SENTINEL-def", label="api")],
    )
    access = UserAccess(
        id=new_id(),
        company=company,
        user=user.id,
        kind="token",
        label="work token",
        secret="SENTINEL-xyz",
        created=datetime.utcnow(),
    )
    access.save()
    repo = Repository(
        id=new_id(),
        company=company,
        key="github.com/acme/proj",
        host="github.com",
        path="acme/proj",
        name="proj",
        roles=["code"],
        owner=user.id,
    )
    repo.save()
    Assignment(id=new_id(), company=company, repository=repo.id, user=user.id, credential=access.id).save()
    AuditEvent(
        company=company,
        actor=user.id,
        action="user_access_create",
        detail={"token": "SENTINEL-audit", "nested": [{"password": "hunter2"}]},
    ).save()
    task = _make_task(company, new_id(), "https://bob:hunter2@github.com/acme/proj", "v1")

    sink = DirectorySink(tmp_path / "out")
    report = ExportReport()
    write_users(sink, company, report)
    write_repositories(sink, company, [task], report)
    write_audit(sink, company, report)
    sink.close()

    written = _tree(tmp_path / "out")
    assert written, "the export wrote nothing"
    for path, data in written.items():
        for sentinel in SENTINELS:
            assert sentinel.encode() not in data, f"{sentinel} found in {path}"


def test_an_api_key_of_a_user_never_leaks(company, tmp_path):
    _user(company, "keyed", credentials=[Credentials(key="KEY-SENTINEL-abc", secret="SECRET-SENTINEL-def")])
    tree = _everything(company, tmp_path / "out")
    for path, data in tree.items():
        assert b"KEY-SENTINEL-abc" not in data, path
        assert b"SECRET-SENTINEL-def" not in data, path


def test_a_repository_lists_its_credential_name_and_no_secret(company, tmp_path):
    user = _user(company, "member")
    access = UserAccess(
        id=new_id(),
        company=company,
        user=user.id,
        kind="token",
        label="team token",
        secret="SENTINEL-xyz",
        created=datetime.utcnow(),
    )
    access.save()
    repo = Repository(
        id=new_id(),
        company=company,
        key="github.com/acme/shared",
        host="github.com",
        path="acme/shared",
        name="shared",
        roles=["dataset"],
        owner=user.id,
    )
    repo.save()
    Assignment(id=new_id(), company=company, repository=repo.id, user=user.id, credential=access.id).save()

    tree = _everything(company, tmp_path / "out")
    listing = yaml.safe_load(tree["repositories.yaml"])
    assert len(listing) == 1
    assert listing[0]["name"] == "shared"
    assert "team token" in repr(listing[0])
    assert b"SENTINEL-xyz" not in tree["repositories.yaml"]


def test_repositories_yaml_has_the_repository_fields_and_the_projects_and_commits_that_used_it(company, tmp_path):
    user = _user(company, "owner")
    project = Project(
        id=new_id(),
        company=company,
        user=user.id,
        name="Cars study",
        basename="Cars study",
        created=datetime.utcnow(),
        last_update=datetime.utcnow(),
    )
    project.save()
    repo = Repository(
        id=new_id(),
        company=company,
        key="github.com/acme/cars",
        host="github.com",
        path="acme/cars",
        name="cars",
        reference="cars",
        roles=["dataset", "code"],
        owner=user.id,
        state="ok",
    )
    repo.save()
    hyperparams = {
        "Datasets": {
            "train/repo": ParamsItem(section="Datasets", name="train/repo", value="acme/cars"),
            "train/commit": ParamsItem(section="Datasets", name="train/commit", value="c0ffee1"),
        }
    }
    _make_task(company, project.id, "https://github.com/acme/trainer", "b4dc0de", hyperparams).save()

    tree = _everything(company, tmp_path / "out")
    entry = yaml.safe_load(tree["repositories.yaml"])[0]
    assert {
        "id": repo.id,
        "host": "github.com",
        "path": "acme/cars",
        "name": "cars",
        "reference": "cars",
        "roles": ["dataset", "code"],
        "owner": user.id,
        "state": "ok",
    }.items() <= entry.items()
    assert entry["projects"] == ["Cars study"]
    assert entry["commits"] == ["c0ffee1"]


def test_a_repository_url_with_userinfo_is_matched_without_userinfo_in_the_archive(company, tmp_path):
    user = _user(company, "owner")
    Repository(
        id=new_id(),
        company=company,
        key="github.com/acme/proj",
        host="github.com",
        path="acme/proj",
        name="proj",
        roles=["code"],
        owner=user.id,
    ).save()
    task = _make_task(company, new_id(), "https://bob:hunter2@github.com/acme/proj.git", "v1")
    sink = DirectorySink(tmp_path / "out")
    write_repositories(sink, company, [task], ExportReport())
    sink.close()
    text = (tmp_path / "out" / "repositories.yaml").read_text(encoding="utf-8")
    assert "hunter2" not in text
    assert "bob" not in text
    assert "acme/proj" in text


def test_audit_jsonl_has_one_scrubbed_json_object_per_event_with_utc_times(company, tmp_path):
    user = _user(company, "admin")
    AuditEvent(
        company=company,
        actor=user.id,
        action="user_access_create",
        ts=datetime(2026, 11, 3, 12, 30, 0),
        detail={"label": "work", "secret": "SENTINEL-audit"},
        ip="10.0.0.1",
    ).save()
    AuditEvent(company=company, actor=user.id, action="user_delete", ts=datetime(2026, 11, 4, 8, 0, 0)).save()
    report = ExportReport()
    sink = DirectorySink(tmp_path / "out")
    write_audit(sink, company, report)
    sink.close()

    lines = (tmp_path / "out" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    events = [json.loads(line) for line in lines]
    assert [e["action"] for e in events] == ["user_access_create", "user_delete"]
    assert events[0]["ts"] == "2026-11-03T12:30:00+00:00"
    assert events[0]["detail"] == {"label": "work", "secret": "<redacted>"}
    assert events[0]["actor"] == user.id
    assert events[0]["ip"] == "10.0.0.1"
    assert "SENTINEL-audit" not in lines[0]
    assert report.to_dict()["counts"]["audit_events"] == 2


def test_every_written_path_matches_the_layout(company, tmp_path):
    user = _user(company, "owner")
    Repository(
        id=new_id(),
        company=company,
        key="github.com/acme/proj",
        host="github.com",
        path="acme/proj",
        name="proj",
        roles=["code"],
        owner=user.id,
    ).save()
    AuditEvent(company=company, actor=user.id, action="login").save()
    tree = _everything(company, tmp_path / "out")
    assert {"users.yaml", "repositories.yaml", "audit.jsonl"} <= set(tree)
    for path in tree:
        if path == "SHA256SUMS":
            continue
        assert layout.matches(path), path
