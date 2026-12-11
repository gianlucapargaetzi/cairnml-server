"""The export command: company choice, the whole archive with fakes, exit codes, the plan and the tar output."""

import hashlib
import io
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from pymongo import errors as mongo_errors

from apiserver.bll.event.event_common import EventType
from apiserver.database.model.audit import AuditEvent
from apiserver.database.model.auth import AuthUser
from apiserver.database.model.datachunk import Datachunk, DatachunkState
from apiserver.database.model.model import Model
from apiserver.database.model.project import Project
from apiserver.database.model.repository import Repository
from apiserver.database.model.task.task import Artifact, Execution, ParamsItem, Script, Task, TaskStatus
from apiserver.database.model.user_access import UserAccess
from apiserver.export import cli, layout
from apiserver.export.cli import ExportOptions, ExportSources, GitAccess, execute, plan_export, run_export
from apiserver.export.errors import DatastoreUnreachable
from apiserver.export.sinks import DirectorySink
from apiserver.tests.db import ensure_db
from apiserver.tests.export_support import FakeObjectReader, dvc_version, new_id

ensure_db()

NOW = datetime(2026, 12, 2, 8, 30, 0, tzinfo=timezone.utc)
MODELS = (AuthUser, Project, Task, Repository, Datachunk, Model, AuditEvent, UserAccess)


@pytest.fixture
def company():
    company_id = f"c-cli-{new_id()}"
    yield company_id
    for model in MODELS:
        model.objects(company=company_id).delete()


class NoGit(GitAccess):
    pass


def sources(company: str, **overrides) -> ExportSources:
    fields = {
        "reader": FakeObjectReader({}),
        "events": lambda c, kind, task_id: [],
        "companies": lambda: [company],
        "git_for": lambda repository: NoGit(),
        "check_buckets": lambda: None,
        "server_version": "9.9.9",
        "api_level": "2.99",
    }
    fields.update(overrides)
    return ExportSources(**fields)


def run(tmp_path: Path, ctx: ExportSources, **options) -> tuple[Path, cli.Outcome]:
    root = tmp_path / "out"
    outcome = run_export(ctx, ExportOptions(**options), lambda top: DirectorySink(root), now=lambda: NOW)
    return root, outcome


def seed_project(company: str, name: str = "demo") -> Project:
    project = Project(
        id=new_id(),
        company=company,
        name=name,
        basename=name,
        created=datetime(2026, 1, 1),
        last_update=datetime(2026, 1, 1),
    )
    project.save()
    return project


def seed_task(company: str, project_id: str | None, **fields) -> Task:
    task = Task(
        id=fields.pop("id", new_id()),
        company=company,
        user="u1",
        name=fields.pop("name", "train"),
        type="training",
        status=fields.pop("status", TaskStatus.completed),
        created=datetime(2026, 1, 2),
        project=project_id,
        **fields,
    )
    task.save()
    return task


def seed_user(company: str) -> AuthUser:
    user = AuthUser(
        id="u1", name="Ada", email="ada@example.test", role="user", company=company, created=datetime(2026, 1, 1)
    )
    user.id = new_id()
    user.save()
    return user


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}


def links(root: Path) -> list[str]:
    return [str(p.relative_to(root)) for p in root.rglob("*") if p.is_symlink()]


# ---- the choice of the company (V-1) -------------------------------------------------------------------------------


def test_two_companies_need_the_company_flag(tmp_path):
    made = []
    ctx = sources("a", companies=lambda: ["a", "b"])
    outcome = run_export(
        ctx, ExportOptions(), lambda top: made.append(top) or DirectorySink(tmp_path / "x"), now=lambda: NOW
    )
    assert outcome.code == 2
    assert "a" in outcome.messages[0] and "b" in outcome.messages[0] and "--company" in outcome.messages[0]
    assert made == []  # nothing was written


def test_with_the_company_flag_the_named_company_is_exported(tmp_path, company):
    seed_project(company, "mine")
    ctx = sources(company, companies=lambda: [company, "other-company"])
    root, outcome = run(tmp_path, ctx, company=company)
    assert outcome.code == 0
    assert yaml.safe_load((root / "export.yaml").read_bytes())["company"] == company


def test_an_unknown_company_is_refused(tmp_path, company):
    root, outcome = run(tmp_path, sources(company), company="nope")
    assert outcome.code == 2 and "nope" in outcome.messages[0]
    assert not root.exists()


# ---- the whole archive ---------------------------------------------------------------------------------------------


def seeded(company: str) -> dict:
    """A project with a finished run (metrics, log, plot, artifact, diff), a run in progress and a free model."""
    project = seed_project(company)
    seed_user(company)
    payload = b"artifact bytes"
    task_id = new_id()
    chunk = Datachunk(
        id=new_id(),
        company=company,
        task=task_id,
        kind="artifact",
        bucket="artifact",
        key=f"{project.id}/{task_id}/out.bin",
        name="out.bin",
        size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        state=DatachunkState.stored,
        created=datetime(2026, 1, 2),
        stored=datetime(2026, 1, 2),
    ).save()
    done = seed_task(
        company,
        project.id,
        id=task_id,
        script=Script(repository="https://u:hunter2@git.example.org/team/code.git", diff="--- a\n+++ b\n"),
        execution=Execution(
            artifacts={
                "result": Artifact(
                    key="result",
                    type="file",
                    uri=f"datachunk://artifact/{task_id}/out.bin",
                    hash="",
                    content_size=0,
                    timestamp=0,
                )
            }
        ),
    )
    running = seed_task(company, project.id, name="running", status=TaskStatus.in_progress)
    events = {
        (EventType.metrics_scalar, task_id): [
            {"metric": "loss", "variant": "train", "iter": i, "value": 1.0 / (i + 1), "timestamp": 1000 + i}
            for i in range(3)
        ],
        (EventType.task_log, task_id): [{"msg": "hello\n", "level": "info", "timestamp": 1000}],
        (EventType.metrics_plot, task_id): [{"metric": "roc", "variant": "a", "iter": 0, "plot_str": '{"data": []}'}],
    }
    return {
        "project": project,
        "done": done,
        "running": running,
        "chunk": chunk,
        "payload": payload,
        "events": events,
        "reader": FakeObjectReader({("artifact", chunk.key): payload}),
    }


def test_the_whole_archive_has_every_section_and_every_path_has_a_pattern(tmp_path, company):
    data = seeded(company)
    ctx = sources(
        company,
        reader=data["reader"],
        events=lambda c, kind, task_id: data["events"].get((kind, task_id), []),
    )
    root, outcome = run(tmp_path, ctx)
    assert outcome.code == 0, outcome.messages
    files = tree(root) | {path: b"" for path in links(root)}
    assert "README.md" in files and "export.yaml" in files and "SHA256SUMS" in files and "users.yaml" in files
    assert "audit.jsonl" not in files  # not asked for
    run_dir = f"projects/demo/runs/train__{data['done'].id}"
    for expected in ("run.yaml", "uncommitted.patch", "console.log", "metrics/loss/train.csv", "plots/roc/a_0.json"):
        assert f"{run_dir}/{expected}" in files, expected
    assert f"{run_dir}/artifacts/result/out.bin" in links(root)
    unmatched = [path for path in files if not layout.matches(path)]
    assert unmatched == []  # V-19: only paths the layout names are written
    assert (root / run_dir / "artifacts/result/out.bin").read_bytes() == data["payload"]


def test_export_yaml_holds_the_documented_fields_and_the_run_in_progress(tmp_path, company):
    data = seeded(company)
    ctx = sources(company, reader=data["reader"], events=lambda c, kind, tid: data["events"].get((kind, tid), []))
    root, _ = run(tmp_path, ctx)
    info = yaml.safe_load((root / "export.yaml").read_bytes())
    assert info["format_version"] == 1
    assert info["server_version"] == "9.9.9" and info["api_level"] == "2.99"
    assert info["started"] == "2026-12-02T08:30:00Z" and info["ended"] == "2026-12-02T08:30:00Z"
    assert info["with_audit"] is False
    assert info["counts"]["runs"] == 2 and info["counts"]["projects"] == 1 and info["counts"]["users"] == 1
    assert info["counts"]["artifacts"] == 1 and info["counts"]["plots"] == 1 and info["counts"]["log_lines"] == 1
    assert info["in_progress"] == [{"run_id": data["running"].id, "name": "running"}]
    assert info["skipped"] == []


def test_the_password_in_a_repository_url_is_nowhere_in_the_archive(tmp_path, company):
    data = seeded(company)
    ctx = sources(company, reader=data["reader"], events=lambda c, kind, tid: data["events"].get((kind, tid), []))
    root, _ = run(tmp_path, ctx)
    assert not [path for path, body in tree(root).items() if b"hunter2" in body]


def test_audit_is_written_only_with_the_flag(tmp_path, company):
    seed_project(company)
    AuditEvent(company=company, ts=datetime(2026, 1, 1), actor="u1", action="login", detail={"token": "T"}).save()
    root, outcome = run(tmp_path, sources(company), with_audit=True)
    assert outcome.code == 0
    lines = (root / "audit.jsonl").read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["detail"] == {"token": "<redacted>"}
    assert yaml.safe_load((root / "export.yaml").read_bytes())["with_audit"] is True


def test_runs_without_a_project_go_to_a_placeholder_project(tmp_path, company):
    task = seed_task(company, None)
    root, _ = run(tmp_path, sources(company))
    assert (root / "projects/_no_project/runs" / f"train__{task.id}" / "run.yaml").is_file()


def test_a_model_no_run_uses_is_written_under_its_project(tmp_path, company):
    project = seed_project(company)
    seed_task(company, project.id)
    Model(
        id=new_id(),
        company=company,
        user="u1",
        name="free",
        created=datetime(2026, 1, 1),
        project=project.id,
        uri="s3://elsewhere/m",
        ready=True,
    ).save()
    root, _ = run(tmp_path, sources(company))
    assert list((root / "projects/demo/models").glob("free__*/model.yaml"))


def test_dataset_versions_a_run_used_are_exported_through_the_cli(tmp_path, company):
    prefix = f"{company}/team/ds"
    stored, listing = dvc_version(prefix, {"a.txt": b"alpha\n"})
    Repository(
        id=new_id(),
        company=company,
        key="github.com/team/ds",
        host="github.com",
        path="team/ds",
        name="ds",
        reference="ds",
        roles=["dataset"],
        owner="admin",
    ).save()
    project = seed_project(company)
    params = {
        "Datasets": {
            f"d/{key}": ParamsItem(section="Datasets", name=f"d/{key}", value=value)
            for key, value in {
                "kind": "dvc",
                "repo": "https://github.com/team/ds",
                "commit": "c1",
                "content_hash": listing,
                "storage": "s3",
            }.items()
        }
    }
    seed_task(company, project.id, hyperparams=params)
    reader = FakeObjectReader({("dataset", key): body for key, body in stored.items()})
    root, outcome = run(tmp_path, sources(company, reader=reader))
    assert outcome.code == 0
    assert (root / "datasets/ds/versions/c1/data/a.txt").read_bytes() == b"alpha\n"


# ---- exit codes (V-18) ---------------------------------------------------------------------------------------------


def test_a_missing_object_is_skipped_and_the_exit_code_stays_zero(tmp_path, company):
    data = seeded(company)
    ctx = sources(company, reader=FakeObjectReader({}), events=lambda c, kind, tid: data["events"].get((kind, tid), []))
    root, outcome = run(tmp_path, ctx)
    assert outcome.code == 0
    skipped = yaml.safe_load((root / "export.yaml").read_bytes())["skipped"]
    assert len(skipped) == 1 and "missing" in skipped[0]["reason"]


def test_one_run_that_fails_unexpectedly_is_skipped_and_the_rest_is_kept(tmp_path, company):
    data = seeded(company)
    bad = data["done"].id

    def events(c, kind, task_id):
        if task_id == bad:
            raise ValueError("boom")
        return []

    root, outcome = run(tmp_path, sources(company, reader=data["reader"], events=events))
    assert outcome.code == 0
    skipped = yaml.safe_load((root / "export.yaml").read_bytes())["skipped"]
    assert {item["item"] for item in skipped} == {
        f"run {bad}: {step}" for step in ("metrics", "log", "plots", "debug images")
    }
    assert {item["reason"] for item in skipped} == {"ValueError: boom"}
    assert (root / "users.yaml").is_file()


def unreachable(*_):
    raise DatastoreUnreachable("Elasticsearch cannot be reached: down")


def test_an_unreachable_event_store_is_fatal(tmp_path, company):
    seeded(company)
    root, outcome = run(tmp_path, sources(company, events=unreachable))
    assert outcome.code == 2 and "Elasticsearch" in outcome.messages[-1]
    assert not (root / "export.yaml").exists()


def test_an_unreachable_object_store_is_fatal_before_anything_is_written(tmp_path, company):
    seed_project(company)
    ctx = sources(company, check_buckets=lambda: unreachable())
    root, outcome = run(tmp_path, ctx)
    assert outcome.code == 2
    assert not (root / "README.md").exists()


def test_a_mongodb_outage_is_fatal(tmp_path, company, monkeypatch):
    seed_project(company)

    def down(*args, **kwargs):
        raise mongo_errors.ServerSelectionTimeoutError("no server")

    monkeypatch.setattr(cli, "write_users", down)
    _, outcome = run(tmp_path, sources(company))
    assert outcome.code == 2 and "MongoDB" in outcome.messages[-1]


def test_an_existing_target_is_never_overwritten(tmp_path, company, capsys):
    target = tmp_path / "x.tar.gz"
    target.write_bytes(b"keep")
    code = execute(sources(company), ExportOptions(out=str(target)))
    assert code == 2 and target.read_bytes() == b"keep"
    assert "exists" in capsys.readouterr().err


def test_an_unwritable_target_is_fatal(tmp_path, company, capsys):
    code = execute(sources(company), ExportOptions(out=str(tmp_path / "no-such-folder" / "x.tar.gz")))
    assert code == 2
    assert "cannot be written" in capsys.readouterr().err


# ---- the tar output ------------------------------------------------------------------------------------------------


def test_the_archive_is_a_tar_gz_with_one_top_folder_and_the_checksums_last(tmp_path, company):
    seeded_data = seeded(company)
    ctx = sources(
        company, reader=seeded_data["reader"], events=lambda c, kind, tid: seeded_data["events"].get((kind, tid), [])
    )
    target = tmp_path / "out.tar.gz"
    assert execute(ctx, ExportOptions(out=str(target))) == 0
    with tarfile.open(target, "r:gz") as archive:
        members = archive.getnames()
    tops = {name.split("/")[0] for name in members}
    assert len(tops) == 1 and tops.pop().startswith("cairnml-export-")
    assert members[-1].endswith("/SHA256SUMS")


def test_the_archive_goes_to_the_given_stream(company):
    seed_project(company)
    buffer = io.BytesIO()
    assert execute(sources(company), ExportOptions(out="-"), stdout=buffer) == 0
    assert tarfile.open(fileobj=io.BytesIO(buffer.getvalue()), mode="r:gz").getnames()[-1].endswith("/SHA256SUMS")


# ---- the plan (V-16) -----------------------------------------------------------------------------------------------


def test_the_plan_counts_distinct_contents_once_and_writes_nothing(tmp_path, company, capsys):
    project = seed_project(company)
    seed_task(company, project.id)
    for name in ("a", "b"):
        Datachunk(
            id=new_id(),
            company=company,
            task=new_id(),
            kind="artifact",
            bucket="artifact",
            key=name,
            name=name,
            size=100,
            sha256="s" * 64,
            state=DatachunkState.stored,
            created=datetime(2026, 1, 1),
            stored=datetime(2026, 1, 1),
        ).save()
    outcome, plan = plan_export(sources(company), ExportOptions(plan=True))
    assert outcome.code == 0
    assert plan.bytes_deduplicated == 100  # the same sha256 twice
    assert plan.counts["runs"] == 1 and plan.counts["projects"] == 1
    assert execute(sources(company), ExportOptions(plan=True, as_json=True), text_out=io.StringIO()) == 0
    assert list(tmp_path.iterdir()) == []


def test_the_plan_refuses_when_there_is_too_little_space(company):
    Datachunk(
        id=new_id(),
        company=company,
        task=new_id(),
        kind="artifact",
        bucket="artifact",
        key="k",
        name="k",
        size=1000,
        sha256="t" * 64,
        state=DatachunkState.stored,
        created=datetime(2026, 1, 1),
        stored=datetime(2026, 1, 1),
    ).save()
    short, _ = plan_export(sources(company), ExportOptions(plan=True, free_bytes=1099))
    enough, _ = plan_export(sources(company), ExportOptions(plan=True, free_bytes=1100))
    assert short.code == 2 and "not enough free space" in short.messages[-1]
    assert enough.code == 0


def _probe_class():
    from mongoengine import Document, StringField
    from mongoengine.connection import get_db

    from apiserver.database.defs import Database

    class Probe(Document):
        meta = {"db_alias": Database.backend, "collection": f"export_probe_{new_id()}", "indexes": ["name"]}
        name = StringField()

    return Probe, get_db(Database.backend)


def test_reading_a_model_does_not_create_its_collection_once_indexes_are_off():
    """mongoengine creates a collection and its indexes on the first query of a model; the export must only read."""
    probe, database = _probe_class()
    cli.stop_creating_indexes()
    assert probe._meta["auto_create_index"] is False
    assert list(probe.objects()) == []
    assert probe._meta["collection"] not in database.list_collection_names()


def test_without_the_switch_the_first_query_does_create_the_collection():
    """The reason for the switch: the same query on a model without it leaves a new, empty collection behind."""
    probe, database = _probe_class()
    assert list(probe.objects()) == []
    try:
        assert probe._meta["collection"] in database.list_collection_names()
    finally:
        database.drop_collection(probe._meta["collection"])


def test_the_plan_counts_the_dataset_objects_a_run_recorded_once(company):
    stored, listing = dvc_version(
        f"{company}/team/ds", {"a.txt": b"alpha\n", "copy.txt": b"alpha\n", "b.txt": b"beta!\n"}
    )
    Repository(
        id=new_id(),
        company=company,
        key="github.com/team/ds",
        host="github.com",
        path="team/ds",
        name="ds",
        reference="ds",
        roles=["dataset"],
        owner="admin",
    ).save()
    params = {
        "Datasets": {
            f"d/{key}": ParamsItem(section="Datasets", name=f"d/{key}", value=value)
            for key, value in {
                "kind": "dvc",
                "repo": "https://github.com/team/ds.git",
                "commit": "c1",
                "content_hash": listing,
                "storage": "s3",
            }.items()
        }
    }
    seed_task(company, seed_project(company).id, hyperparams=params)
    reader = FakeObjectReader({("dataset", key): body for key, body in stored.items()})
    _, plan = plan_export(sources(company, reader=reader), ExportOptions(plan=True))
    assert plan.bytes_deduplicated == len(b"alpha\n") + len(b"beta!\n")  # alpha is one object, listed twice
    assert plan.counts["distinct_files"] == 2


def test_writing_to_a_file_refuses_when_the_folder_has_too_little_space(tmp_path, company, monkeypatch, capsys):
    """AC-16 without the script: the command itself checks the free space of the target's folder."""
    Datachunk(
        id=new_id(),
        company=company,
        task=new_id(),
        kind="artifact",
        bucket="artifact",
        key="k",
        name="k",
        size=1000,
        sha256="u" * 64,
        state=DatachunkState.stored,
        created=datetime(2026, 1, 1),
        stored=datetime(2026, 1, 1),
    ).save()
    monkeypatch.setattr(cli.shutil, "disk_usage", lambda folder: type("U", (), {"free": 1099})())
    target = tmp_path / "x.tar.gz"
    assert execute(sources(company), ExportOptions(out=str(target))) == 2
    assert "not enough free space" in capsys.readouterr().err
    assert not target.exists()
    monkeypatch.setattr(cli.shutil, "disk_usage", lambda folder: type("U", (), {"free": 1100})())
    assert execute(sources(company), ExportOptions(out=str(target))) == 0
    assert target.exists()


def test_a_write_attempted_during_the_export_is_refused_and_recorded(tmp_path, company):
    """AC-17: whatever the readers call, nothing is written to MongoDB; the attempt is a skipped item."""
    project = seed_project(company)
    task = seed_task(company, project.id)

    def events(c, kind, task_id):
        Project(id=new_id(), company=company, name="sneaky", basename="sneaky").save()
        return []

    target = tmp_path / "x.tar.gz"
    assert execute(sources(company, events=events), ExportOptions(out=str(target))) == 0
    assert Project.objects(company=company, name="sneaky").count() == 0
    with tarfile.open(target) as archive:
        info = yaml.safe_load(archive.extractfile(next(m for m in archive if m.name.endswith("/export.yaml"))).read())
    assert any(
        item["item"].startswith(f"run {task.id}") and "WriteRefused" in item["reason"] for item in info["skipped"]
    )


def test_the_servers_git_access_runs_without_writing(company, monkeypatch):
    """The server's access code saves a cached answer and a last-used time when it resolves a credential; the export
    asks it inside skipping_writes, so the repository record stays as it was."""
    from apiserver.export.readonly import refused_writes

    repository = Repository(
        id=new_id(),
        company=company,
        key="github.com/team/ds",
        host="github.com",
        path="team/ds",
        name="ds",
        roles=["dataset"],
        owner="admin",
    ).save()

    class Reader:
        def default_branch_head(self, path):
            repository.anonymous = True
            repository.save()  # what repository_access.anonymous does
            return "main", "c9"

        def close(self):
            pass

    monkeypatch.setattr("apiserver.bll.repository_registry.reader_for", lambda repo, user: Reader())
    with refused_writes():
        access = cli._ServerGit(repository)
        assert access.newest_commit_of() == "c9"
    assert Repository.objects.get(id=repository.id).anonymous is None


def test_a_failing_step_of_a_run_does_not_cost_the_rest_of_the_run(tmp_path, company):
    """Debug-image events that cannot be read must not drop the artifacts and models of the run."""
    data = seeded(company)

    def events(c, kind, task_id):
        if kind == EventType.metrics_image:
            raise RuntimeError("the index is broken")
        return data["events"].get((kind, task_id), [])

    root, outcome = run(tmp_path, sources(company, reader=data["reader"], events=events))
    assert outcome.code == 0
    run_dir = f"projects/demo/runs/train__{data['done'].id}"
    assert (root / run_dir / "artifacts/result/out.bin").read_bytes() == data["payload"]
    assert (root / run_dir / "metrics/loss/train.csv").is_file()
    skipped = yaml.safe_load((root / "export.yaml").read_bytes())["skipped"]
    assert sorted(item["item"] for item in skipped) == sorted(
        f"run {task.id}: debug images" for task in (data["done"], data["running"])
    )


def test_a_project_with_a_model_and_no_runs_still_gets_the_model(tmp_path, company):
    project = seed_project(company, "modelsonly")
    Model(
        id=new_id(),
        company=company,
        user="u1",
        name="lonely",
        created=datetime(2026, 1, 1),
        project=project.id,
        uri="s3://elsewhere/m",
        ready=True,
    ).save()
    root, outcome = run(tmp_path, sources(company))
    assert outcome.code == 0
    assert (root / "projects/modelsonly/project.yaml").is_file()
    assert list((root / "projects/modelsonly/models").glob("lonely__*/model.yaml"))


def test_one_dataset_version_that_fails_does_not_cost_the_other_versions(tmp_path, company):
    stored, listing = dvc_version(f"{company}/team/ds", {"a.txt": b"alpha\n"})
    Repository(
        id=new_id(),
        company=company,
        key="github.com/team/ds",
        host="github.com",
        path="team/ds",
        name="ds",
        reference="ds",
        roles=["dataset"],
        owner="admin",
    ).save()

    class Flaky(GitAccess):
        def resolve_via_git(self, commit):
            if commit == "bad":
                raise ValueError("data.dvc is not valid")
            return None

        def newest_commit_of(self):
            return "bad"

    params = {
        "Datasets": {
            f"d/{key}": ParamsItem(section="Datasets", name=f"d/{key}", value=value)
            for key, value in {
                "kind": "dvc",
                "repo": "https://github.com/team/ds",
                "commit": "c1",
                "content_hash": listing,
                "storage": "s3",
            }.items()
        }
    }
    seed_task(company, seed_project(company).id, hyperparams=params)
    reader = FakeObjectReader({("dataset", key): body for key, body in stored.items()})
    root, outcome = run(tmp_path, sources(company, reader=reader, git_for=lambda repository: Flaky()))
    assert outcome.code == 0
    assert (root / "datasets/ds/versions/c1/data/a.txt").read_bytes() == b"alpha\n"
    skipped = yaml.safe_load((root / "export.yaml").read_bytes())["skipped"]
    assert any("bad" in item["item"] and "data.dvc is not valid" in item["reason"] for item in skipped)


def test_a_git_answer_that_is_not_valid_yaml_is_no_answer(company, monkeypatch):
    repository = Repository(
        id=new_id(),
        company=company,
        key="github.com/team/ds",
        host="github.com",
        path="team/ds",
        name="ds",
        roles=["dataset"],
        owner="admin",
    ).save()

    class Reader:
        def read_file(self, path, name, commit):
            return b"outs: [unclosed"

        def close(self):
            pass

    monkeypatch.setattr("apiserver.bll.repository_registry.reader_for", lambda repo, user: Reader())
    access = cli._ServerGit(repository)
    assert access.resolve_via_git("c1") is None


def test_the_plan_also_counts_the_newest_commit_of_a_dataset(company):
    """The export writes the newest commit too, so the plan must count its objects (the space check depends on it)."""
    stored, listing = dvc_version(f"{company}/team/ds", {"a.txt": b"alpha\n", "n.txt": b"newest bytes"})
    Repository(
        id=new_id(),
        company=company,
        key="github.com/team/ds",
        host="github.com",
        path="team/ds",
        name="ds",
        reference="ds",
        roles=["dataset"],
        owner="admin",
    ).save()

    class Newest(GitAccess):
        closed = False

        def newest_commit_of(self):
            return "head"

        def resolve_via_git(self, commit):
            return listing if commit == "head" else None

        def close(self):
            Newest.closed = True

    reader = FakeObjectReader({("dataset", key): body for key, body in stored.items()})
    _, plan = plan_export(
        sources(company, reader=reader, git_for=lambda repository: Newest()), ExportOptions(plan=True)
    )
    assert plan.bytes_deduplicated == len(b"alpha\n") + len(b"newest bytes")
    assert Newest.closed


def test_a_failed_export_to_a_file_leaves_no_partial_archive(tmp_path, company):
    seeded(company)
    target = tmp_path / "x.tar.gz"
    assert execute(sources(company, events=unreachable), ExportOptions(out=str(target))) == 2
    assert not target.exists()
