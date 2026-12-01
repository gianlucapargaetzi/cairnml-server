"""Projects, runs and report texts: the documents of the archive and the writers that put them in it."""

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

import yaml

from apiserver.database.model.project import Project
from apiserver.database.model.task.task import Script, Task, TaskStatus
from apiserver.export.datasets import key_of
from apiserver.export.names import dataset_dir, named_dir, project_path, run_folder, run_path, safe_name
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink
from apiserver.export.used import datasets_used, repository_reference, strip_userinfo, strip_userinfo_in_text

IN_PROGRESS = (TaskStatus.created, TaskStatus.queued, TaskStatus.in_progress, TaskStatus.publishing)


def _plain(value: Any) -> Any:
    """The value as plain YAML-ready data: mappings become dicts, sequences lists, datetimes ISO-8601 UTC strings."""
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _iso(value: datetime | None) -> str | None:
    """An ISO-8601 UTC string; a naive datetime is UTC, as the server stores them. None stays None."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def dump_yaml(obj: Any) -> bytes:
    """The object as UTF-8 YAML, keys in the order given."""
    return yaml.safe_dump(_plain(obj), sort_keys=False, allow_unicode=True).encode("utf-8")


def project_document(project: Project) -> dict:
    """The project as the archive stores it: identity, description, tags and the hidden flag."""
    system_tags = list(project.system_tags or [])
    return {
        "id": project.id,
        "name": project.name,
        "basename": project.basename,
        "description": project.description,
        "created": _iso(project.created),
        "last_update": _iso(project.last_update),
        "tags": list(project.tags or []),
        "system_tags": system_tags,
        "hidden": "hidden" in system_tags,
        "parent": project.parent,
    }


def _item(item: Any) -> dict:
    """A parameter or configuration item: its value, type and description."""
    value = strip_userinfo_in_text(item.value) if isinstance(item.value, str) else item.value
    return {"value": value, "type": item.type, "description": item.description}


def _section_items(section: Mapping | None) -> dict:
    """A two-level map of items, as stored: section or name to item, each item as _item gives it."""
    return {
        outer: {inner: _item(item) for inner, item in (items or {}).items()} for outer, items in (section or {}).items()
    }


def _models(task: Task) -> dict:
    """The input and output models of a run, by name and model id."""
    models = task.models
    if models is None:
        return {"input": [], "output": []}
    return {
        side: [{"name": m.name, "model": m.model, "updated": _iso(m.updated)} for m in (getattr(models, side) or [])]
        for side in ("input", "output")
    }


def _datasets(hyperparams: dict) -> list[dict]:
    """The datasets of a run as datasets_used gives them, with userinfo stripped from the repository URL."""
    return [{**dataset, "repo": strip_userinfo(dataset["repo"])} for dataset in datasets_used(hyperparams)]


def _script(task: Task) -> dict:
    """The script of a run without its diff, the repository without userinfo and its host, owner and name."""
    script = task.script if task.script is not None else Script()
    repository = script.repository or ""
    return {
        "binary": script.binary,
        "repository": strip_userinfo(repository),
        "repository_ref": repository_reference(repository) if repository else None,
        "branch": script.branch,
        "tag": script.tag,
        "version_num": script.version_num,
        "entry_point": script.entry_point,
        "working_dir": script.working_dir,
        "requirements": dict(script.requirements or {}),
    }


def run_document(task: Task, users: dict[str, str]) -> dict:
    """The run as the archive stores it, keys in the documented order; the diff is not part of it."""
    hyperparams = _section_items(task.hyperparams)
    execution = task.execution
    system_tags = list(task.system_tags or [])
    return {
        "id": task.id,
        "name": task.name,
        "display_name": task.display_name,
        "project": task.project,
        "type": task.type,
        "status": task.status,
        "status_reason": task.status_reason,
        "status_message": task.status_message,
        "user": {"id": task.user, "name": users.get(task.user)},
        "tags": list(task.tags or []),
        "system_tags": system_tags,
        "archived": "archived" in system_tags,
        "created": _iso(task.created),
        "started": _iso(task.started),
        "completed": _iso(task.completed),
        "last_update": _iso(task.last_update),
        "comment": task.comment,
        "queue": execution.queue if execution is not None else None,
        "framework": execution.framework if execution is not None else None,
        "script": _script(task),
        "hyperparams": hyperparams,
        "configuration": {name: _item(item) for name, item in (task.configuration or {}).items()},
        "runtime": dict(task.runtime or {}),
        "container": dict(task.container or {}),
        "models": _models(task),
        "last_metrics": {
            metric: {variant: _plain(event.to_mongo().to_dict()) for variant, event in variants.items()}
            for metric, variants in (task.last_metrics or {}).items()
        },
        "datasets": _datasets(hyperparams),
    }


def _version_path(dataset: dict, folders: Mapping[str, str]) -> str | None:
    """The archive path of the dataset version a run used, or None when the run recorded no commit.

    The folder is the one the dataset is exported to (``folders``, by repository key) when the server has a record of
    the repository; otherwise the name the run recorded.
    """
    if not dataset["commit"]:
        return None
    folder = folders.get(key_of(dataset["repo"])) if dataset["repo"] else None
    return f"datasets/{folder or dataset_dir(dataset['reference'] or dataset['alias'])}/versions/{dataset['commit']}"


def write_project(
    sink: Sink,
    project: Project,
    tasks: list[Task],
    users: dict[str, str],
    report: ExportReport,
    *,
    taken: set[str] | None = None,
    project_dir: str | None = None,
    dataset_folders: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Write one project and its runs; returns {task id: run path}.

    Pass the same ``taken`` set for every project, or the folder the caller already chose as ``project_dir``.
    ``dataset_folders`` maps a repository key to the folder its dataset is exported to, for datasets.yaml.
    """
    if project_dir is None:
        project_dir = named_dir(project.name, project.id, set() if taken is None else taken)
    folders = dataset_folders or {}
    base = project_path(project_dir)
    sink.put_bytes(f"{base}/project.yaml", dump_yaml(project_document(project)))
    report.count("projects")
    paths: dict[str, str] = {}
    for task in tasks:
        doc = run_document(task, users)
        folder = run_path(project_dir, run_folder(task.name, task.id))
        sink.put_bytes(f"{folder}/run.yaml", dump_yaml(doc))
        sink.put_bytes(
            f"{folder}/datasets.yaml",
            dump_yaml([{**dataset, "path": _version_path(dataset, folders)} for dataset in doc["datasets"]]),
        )
        diff = task.script.diff if task.script is not None else None
        if diff:
            sink.put_bytes(f"{folder}/uncommitted.patch", diff.encode("utf-8"))
        if task.type == "report" and task.report:
            sink.put_bytes(f"{base}/reports/{safe_name(task.name)}__{task.id}.md", task.report.encode("utf-8"))
        if task.status in IN_PROGRESS:
            report.in_progress(task.id, task.name)
        report.count("runs")
        paths[task.id] = folder
    return paths
