"""Projects, runs and report texts of the export: documents from the database and what the writers put in the archive."""

from datetime import datetime, timezone
from pathlib import Path

import yaml

from apiserver.database.model.project import Project
from apiserver.database.model.task.task import ConfigurationItem, ParamsItem, Task, TaskStatus
from apiserver.export.layout import matches
from apiserver.export.render_runs import project_document, run_document, write_project
from apiserver.export.report import ExportReport
from apiserver.export.sinks import DirectorySink
from apiserver.tests.db import ensure_db
from apiserver.tests.export_support import new_id

ensure_db()

REPO_WITH_PASSWORD = "https://oauth2:SECRETPW@git.example.org/team/proj.git"
DIFF = "diff --git a/train.py b/train.py\n+print(1)\n"


def make_project(company: str, name: str, project_id: str | None = None) -> Project:
    """A saved project with the given name, owned by one user of the company."""
    project = Project(
        id=project_id or new_id(),
        company=company,
        user="u-owner",
        name=name,
        basename=name,
        created=datetime(2026, 1, 1, 10, 0, 0),
        last_update=datetime(2026, 1, 1, 11, 0, 0),
        tags=["p-tag"],
        system_tags=[],
        description="a project",
    )
    project.save()
    return project


def make_task(company: str, project_id: str, name: str, **fields) -> Task:
    """A saved training task of the project, reloaded from the database."""
    task = Task(
        id=fields.pop("id", new_id()),
        company=company,
        user="u-owner",
        name=name,
        type=fields.pop("type", "training"),
        status=fields.pop("status", TaskStatus.completed),
        created=datetime(2026, 1, 2, 3, 4, 5),
        project=project_id,
        **fields,
    )
    task.save()
    return Task.objects(id=task.id).get()


def full_task(company: str, project_id: str) -> Task:
    """A run with parameters, configuration, a script with a password in its URL, a diff and a Datasets section."""
    hyperparams = {
        "General": {"lr": ParamsItem(section="General", name="lr", value="0.1", type="float")},
        "Datasets": {
            "train/kind": ParamsItem(section="Datasets", name="train/kind", value="dvc"),
            "train/repo": ParamsItem(
                section="Datasets", name="train/repo", value="https://git.example.org/team/ds.git"
            ),
            "train/commit": ParamsItem(section="Datasets", name="train/commit", value="c0ffee"),
            "train/content_hash": ParamsItem(section="Datasets", name="train/content_hash", value="md5-1"),
            "train/storage": ParamsItem(section="Datasets", name="train/storage", value="dvc"),
            "train/id": ParamsItem(section="Datasets", name="train/id", value="ds-1"),
            "train/reference": ParamsItem(section="Datasets", name="train/reference", value="team/ds"),
        },
    }
    configuration = {"env": ConfigurationItem(name="env", value="prod", type="str")}
    return make_task(
        company,
        project_id,
        "train-a",
        id="run-" + new_id(),
        display_name="Train A",
        comment="first run",
        tags=["t1"],
        started=datetime(2026, 1, 2, 3, 5, 0),
        completed=datetime(2026, 1, 2, 4, 0, 0),
        last_update=datetime(2026, 1, 2, 4, 0, 1),
        script={
            "binary": "python3",
            "repository": REPO_WITH_PASSWORD,
            "branch": "main",
            "version_num": "abc123",
            "entry_point": "train.py",
            "working_dir": ".",
            "requirements": {"pip": {"packages": "numpy"}},
            "diff": DIFF,
        },
        hyperparams=hyperparams,
        configuration=configuration,
        runtime={"platform": "linux"},
        container={"image": "python:3.11"},
        execution={"framework": "PyTorch"},
    )


def read_yaml(root: Path, path: str):
    """The YAML document at a path of the written archive."""
    return yaml.safe_load((root / path).read_bytes())


def written_files(root: Path) -> list[str]:
    """Every regular file under root as an archive path, store objects included."""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


EXPECTED_RUN = {
    "id": None,
    "name": "train-a",
    "display_name": "Train A",
    "project": None,
    "type": "training",
    "status": "completed",
    "status_reason": None,
    "status_message": None,
    "user": {"id": "u-owner", "name": "Ada Lovelace"},
    "tags": ["t1"],
    "system_tags": [],
    "archived": False,
    "created": "2026-01-02T03:04:05+00:00",
    "started": "2026-01-02T03:05:00+00:00",
    "completed": "2026-01-02T04:00:00+00:00",
    "last_update": "2026-01-02T04:00:01+00:00",
    "comment": "first run",
    "queue": None,
    "framework": "PyTorch",
    "script": {
        "binary": "python3",
        "repository": "https://git.example.org/team/proj.git",
        "repository_ref": {"host": "git.example.org", "owner": "team", "repo": "proj"},
        "branch": "main",
        "tag": None,
        "version_num": "abc123",
        "entry_point": "train.py",
        "working_dir": ".",
        "requirements": {"pip": {"packages": "numpy"}},
    },
    "hyperparams": {
        "General": {"lr": {"value": "0.1", "type": "float", "description": None}},
        "Datasets": {
            "train/kind": {"value": "dvc", "type": None, "description": None},
            "train/repo": {"value": "https://git.example.org/team/ds.git", "type": None, "description": None},
            "train/commit": {"value": "c0ffee", "type": None, "description": None},
            "train/content_hash": {"value": "md5-1", "type": None, "description": None},
            "train/storage": {"value": "dvc", "type": None, "description": None},
            "train/id": {"value": "ds-1", "type": None, "description": None},
            "train/reference": {"value": "team/ds", "type": None, "description": None},
        },
    },
    "configuration": {"env": {"value": "prod", "type": "str", "description": None}},
    "runtime": {"platform": "linux"},
    "container": {"image": "python:3.11"},
    "models": {"input": [], "output": []},
    "last_metrics": {},
    "datasets": [
        {
            "alias": "train",
            "kind": "dvc",
            "repo": "https://git.example.org/team/ds.git",
            "commit": "c0ffee",
            "content_hash": "md5-1",
            "storage": "dvc",
            "id": "ds-1",
            "reference": "team/ds",
        }
    ],
}

RUN_KEYS = [
    "id",
    "name",
    "display_name",
    "project",
    "type",
    "status",
    "status_reason",
    "status_message",
    "user",
    "tags",
    "system_tags",
    "archived",
    "created",
    "started",
    "completed",
    "last_update",
    "comment",
    "queue",
    "framework",
    "script",
    "hyperparams",
    "configuration",
    "runtime",
    "container",
    "models",
    "last_metrics",
    "datasets",
]


def test_run_document_is_the_exact_dict_without_password_or_diff(tmp_path):
    company = new_id()
    project = make_project(company, "proj-" + new_id()[:8])
    task = full_task(company, project.id)
    doc = run_document(task, {"u-owner": "Ada Lovelace"})
    expected = dict(EXPECTED_RUN, id=task.id, project=project.id)
    assert doc == expected
    assert "SECRETPW" not in repr(doc)
    assert "diff" not in doc["script"]


def test_run_yaml_has_the_keys_in_the_stated_order_and_no_diff(tmp_path):
    company = new_id()
    project = make_project(company, "order-" + new_id()[:8])
    task = full_task(company, project.id)
    root = tmp_path / "out"
    sink = DirectorySink(root)
    write_project(sink, project, [task], {"u-owner": "Ada Lovelace"}, ExportReport())
    sink.close()
    run_dir = f"projects/{_project_dirs(root)[0]}/runs/{_only_run_dir(root)}"
    run = read_yaml(root, f"{run_dir}/run.yaml")
    assert list(run) == RUN_KEYS
    assert "+print(1)" not in (root / f"{run_dir}/run.yaml").read_text(encoding="utf-8")


def _project_dirs(root: Path) -> list[str]:
    return sorted(p.name for p in (root / "projects").iterdir() if p.is_dir())


def _only_run_dir(root: Path) -> str:
    project_dir = _project_dirs(root)[0]
    runs = sorted(p.name for p in (root / "projects" / project_dir / "runs").iterdir())
    return runs[0]


def test_project_document_has_the_fields_and_a_hidden_flag():
    company = new_id()
    project = make_project(company, "doc-" + new_id()[:8])
    doc = project_document(project)
    assert doc["id"] == project.id
    assert doc["name"] == project.name
    assert doc["description"] == "a project"
    assert doc["tags"] == ["p-tag"]
    assert doc["hidden"] is False
    assert doc["created"] == "2026-01-01T10:00:00+00:00"


def test_no_diff_gives_no_patch_file(tmp_path):
    company = new_id()
    project = make_project(company, "nodiff-" + new_id()[:8])
    task = make_task(company, project.id, "no-diff-run", script={"repository": "", "diff": ""})
    root = tmp_path / "out"
    sink = DirectorySink(root)
    runs = write_project(sink, project, [task], {}, ExportReport())
    sink.close()
    run_dir = runs[task.id]
    assert (root / run_dir / "run.yaml").is_file()
    assert (root / run_dir / "datasets.yaml").is_file()
    assert not (root / run_dir / "uncommitted.patch").exists()


def test_diff_is_written_as_a_patch_and_not_inside_run_yaml(tmp_path):
    company = new_id()
    project = make_project(company, "patch-" + new_id()[:8])
    task = full_task(company, project.id)
    root = tmp_path / "out"
    sink = DirectorySink(root)
    runs = write_project(sink, project, [task], {}, ExportReport())
    sink.close()
    run_dir = runs[task.id]
    assert (root / run_dir / "uncommitted.patch").read_bytes().decode("utf-8") == DIFF
    assert "+print(1)" not in (root / run_dir / "run.yaml").read_text(encoding="utf-8")


def test_datasets_yaml_gives_the_path_of_each_version(tmp_path):
    company = new_id()
    project = make_project(company, "dsyaml-" + new_id()[:8])
    task = full_task(company, project.id)
    root = tmp_path / "out"
    sink = DirectorySink(root)
    runs = write_project(sink, project, [task], {}, ExportReport())
    sink.close()
    datasets = read_yaml(root, f"{runs[task.id]}/datasets.yaml")
    assert len(datasets) == 1
    assert datasets[0]["alias"] == "train"
    assert datasets[0]["path"] == "datasets/team_ds/versions/c0ffee"


def test_archived_task_has_archived_true(tmp_path):
    company = new_id()
    project = make_project(company, "arch-" + new_id()[:8])
    task = make_task(company, project.id, "old-run", system_tags=["archived"])
    doc = run_document(task, {})
    assert doc["archived"] is True
    assert doc["system_tags"] == ["archived"]


def test_report_task_writes_the_markdown_file(tmp_path):
    company = new_id()
    project = make_project(company, "rep-" + new_id()[:8])
    task = make_task(
        company,
        project.id,
        "weekly report",
        type="report",
        report="# Weekly\n\nAll good.\n",
    )
    root = tmp_path / "out"
    sink = DirectorySink(root)
    runs = write_project(sink, project, [task], {}, ExportReport())
    sink.close()
    project_dir = runs[task.id].split("/")[1]
    report_path = f"projects/{project_dir}/reports/weekly report__{task.id}.md"
    assert (root / report_path).read_text(encoding="utf-8") == "# Weekly\n\nAll good.\n"
    assert (root / runs[task.id] / "run.yaml").is_file()


def test_two_projects_with_colliding_safe_names_get_distinct_folders(tmp_path):
    company = new_id()
    first = make_project(company, "a/b", project_id=new_id())
    second = make_project(company, "a_b", project_id=new_id())
    root = tmp_path / "out"
    sink = DirectorySink(root)
    taken: set[str] = set()
    write_project(sink, first, [], {}, ExportReport(), taken=taken)
    write_project(sink, second, [], {}, ExportReport(), taken=taken)
    sink.close()
    dirs = _project_dirs(root)
    assert len(dirs) == 2
    assert "a_b" in dirs
    assert "a_b__" + second.id in dirs


def test_in_progress_runs_are_recorded_in_the_report(tmp_path):
    company = new_id()
    project = make_project(company, "prog-" + new_id()[:8])
    running = make_task(company, project.id, "running-run", status=TaskStatus.in_progress)
    queued = make_task(company, project.id, "queued-run", status=TaskStatus.queued)
    done = make_task(company, project.id, "done-run", status=TaskStatus.completed)
    report = ExportReport()
    sink = DirectorySink(tmp_path / "out")
    write_project(sink, project, [running, queued, done], {}, report)
    sink.close()
    recorded = report.to_dict()["in_progress"]
    assert {"run_id": running.id, "name": "running-run"} in recorded
    assert {"run_id": queued.id, "name": "queued-run"} in recorded
    assert all(item["run_id"] != done.id for item in recorded)
    assert report.to_dict()["counts"]["runs"] == 3
    assert report.to_dict()["counts"]["projects"] == 1


def test_every_written_path_matches_the_layout(tmp_path):
    company = new_id()
    project = make_project(company, "layout-" + new_id()[:8])
    tasks = [
        full_task(company, project.id),
        make_task(company, project.id, "report-run", type="report", report="text"),
    ]
    root = tmp_path / "out"
    sink = DirectorySink(root)
    write_project(sink, project, tasks, {}, ExportReport())
    sink.close()
    files = written_files(root)
    assert files
    for path in files:
        assert matches(path), path


def test_datetimes_are_iso_utc_strings(tmp_path):
    company = new_id()
    project = make_project(company, "utc-" + new_id()[:8])
    task = make_task(company, project.id, "utc-run")
    doc = run_document(task, {})
    assert doc["created"] == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc).isoformat()
    assert doc["started"] is None


def test_a_token_inside_a_parameter_or_configuration_value_is_not_exported(tmp_path):
    company = new_id()
    project = make_project(company, "tokens")
    params = {
        "Datasets": {
            "d/repo": ParamsItem(
                section="Datasets", name="d/repo", value="https://x-access-token:ghp_SECRET@github.com/o/data"
            ),
        },
        "General": {
            "remote": ParamsItem(section="General", name="remote", value="https://bot:ghp_SECRET2@host/o/r.git")
        },
    }
    configuration = {
        "cfg": ConfigurationItem(name="cfg", value="url: https://u:ghp_SECRET3@h/p\nother: 1", type="yaml")
    }
    task = make_task(company, project.id, "token-run", hyperparams=params, configuration=configuration)
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()
    write_project(sink, project, [task], {}, report)
    sink.close()
    written = b"".join(p.read_bytes() for p in (tmp_path / "out").rglob("*") if p.is_file() and not p.is_symlink())
    assert b"ghp_SECRET" not in written
    assert b"https://github.com/o/data" in written and b"other: 1" in written


def test_datasets_yaml_points_at_the_folder_the_dataset_is_exported_to(tmp_path):
    """A run that records only the repository address names the dataset by its alias, but the dataset's folder is named
    from the server's repository record: the path must be the folder that exists."""
    company = new_id()
    project = make_project(company, "paths-" + new_id()[:8])
    params = {
        "Datasets": {
            "d/repo": ParamsItem(section="Datasets", name="d/repo", value="https://github.com/team/ds.git"),
            "d/commit": ParamsItem(section="Datasets", name="d/commit", value="c1"),
        }
    }
    task = make_task(company, project.id, "uses-ds", hyperparams=params)
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()
    runs = write_project(sink, project, [task], {}, report, dataset_folders={"github.com/team/ds": "the-real-folder"})
    sink.close()
    datasets = read_yaml(tmp_path / "out", f"{runs[task.id]}/datasets.yaml")
    assert datasets[0]["path"] == "datasets/the-real-folder/versions/c1"


def test_a_project_directory_given_by_the_caller_is_used(tmp_path):
    company = new_id()
    project = make_project(company, "given-" + new_id()[:8])
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()
    write_project(sink, project, [], {}, report, project_dir="chosen")
    sink.close()
    assert (tmp_path / "out/projects/chosen/project.yaml").is_file()
