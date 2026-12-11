"""Files of a run and of a project that are stored as datachunks: artifacts, models and debug samples.

A stored file is written once under the content store and linked from its place. A missing or damaged object is a
skipped item with its reason; an address outside CairnML is described in its metadata file only. Unreachable object
storage is not caught here, it ends the export.
"""

import hashlib
from datetime import timezone
from typing import Any

import yaml

from apiserver.bll.datachunks import LOCATION_PREFIX, parse_location
from apiserver.database.model.datachunk import Datachunk, DatachunkState
from apiserver.database.model.model import Model
from apiserver.database.model.task.task import Task
from apiserver.export import names
from apiserver.export.errors import ExportIntegrityError
from apiserver.export.objects import ObjectReader
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink

STORED_OUTSIDE = "stored outside CairnML"
RESERVED_FILES = ("artifact.yaml", "model.yaml")


def _yaml(meta: dict[str, Any]) -> bytes:
    """The metadata file as UTF-8 YAML, keys in the order given."""
    return yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).encode("utf-8")


def _iso(value: Any) -> str | None:
    """A datetime as ISO-8601 UTC; the server stores naive UTC datetimes."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _file_name(name: str) -> str:
    """The file name of a stored object: the last part of its name (a stored name is a path such as
    ``<project>/<run>/artifacts/<artifact>/<file>``), made safe, and never the name of a metadata file."""
    base = names.safe_name(name.rsplit("/", 1)[-1])
    return f"_{base}" if base in RESERVED_FILES else base


def _parse(uri: str) -> tuple[str, str, str] | None:
    """(kind, task id, name) of a datachunk address, or None when the address is malformed."""
    try:
        return parse_location(uri)
    except ValueError:
        return None


def _find_stored(company: str, kind: str, task_id: str, name: str) -> Datachunk | None:
    """The newest stored index row for a task, kind and name (the same rule as bll.datachunks.find_stored)."""
    return (
        Datachunk.objects(company=company, task=task_id, kind=kind, name=name, state=DatachunkState.stored)
        .order_by("-stored")
        .first()
    )


def _link(sink: Sink, reader: ObjectReader, chunk: Datachunk, place: str, report: ExportReport) -> str:
    """Store the object of chunk once and link place to it. Returns the reason it failed, or '' when linked."""
    key = f"sha256-{chunk.sha256}"
    try:
        if not sink.has_object(key):
            stream = reader.open(chunk.bucket, chunk.key)
            try:
                sink.put_object(key, chunk.size, stream, expect_sha256=chunk.sha256)
            finally:
                stream.close()
        sink.link(place, key)
        report.count("files")
    except FileNotFoundError:
        return "the object is missing from the object storage"
    except ExportIntegrityError as exc:
        return f"the stored object is damaged: {exc}"
    return ""


def _store_address(
    sink: Sink,
    reader: ObjectReader,
    report: ExportReport,
    company: str,
    uri: str,
    dir_path: str,
    taken: set[str],
    ident: str,
    prefix: str = "",
) -> tuple[Datachunk | None, str, str | None]:
    """Link the file at address uri into dir_path. Returns (index row or None, reason or '', place or None)."""
    if not uri:
        return None, "the item has no file address", None
    if not uri.startswith(LOCATION_PREFIX):
        return None, STORED_OUTSIDE, None
    parsed = _parse(uri)
    if parsed is None:
        return None, "the address is not a datachunk location", None
    kind, task_id, name = parsed
    place = f"{dir_path}/{names.unique_name(prefix + _file_name(name), ident, taken)}"
    chunk = _find_stored(company, kind, task_id, name)
    if chunk is None:
        return None, "no stored object is indexed for this address", place
    return chunk, _link(sink, reader, chunk, place, report), place


def _file_facts(chunk: Datachunk | None, reason: str) -> dict[str, Any]:
    """The facts of a stored file as the metadata file states them."""
    facts: dict[str, Any] = {"exported": not reason}
    if chunk is not None:
        facts.update(size=chunk.size, sha256=chunk.sha256, content_type=chunk.content_type or "")
    if reason:
        facts["reason"] = reason
    return facts


def _record_failure(report: ExportReport, item: str, reason: str) -> None:
    """Skip an item that should have been exported; an address outside CairnML is expected, not a skip."""
    if reason and reason != STORED_OUTSIDE:
        report.skip(item, reason)


def _write_model(sink: Sink, reader: ObjectReader, model: Model, dir_path: str, report: ExportReport) -> None:
    """One model: its file (when it is stored) and model.yaml."""
    chunk, reason, place = _store_address(
        sink, reader, report, model.company, model.uri or "", dir_path, set(), model.id
    )
    meta: dict[str, Any] = {
        "name": model.name,
        "id": model.id,
        "framework": model.framework or "",
        "comment": model.comment or "",
        "tags": list(model.tags or []),
        "design": dict(model.design or {}),
        "created": _iso(model.created),
        "original_address": model.uri or "",
    }
    meta.update(_file_facts(chunk, reason))
    sink.put_bytes(f"{dir_path}/model.yaml", _yaml(meta))
    report.count("models")
    _record_failure(report, place or dir_path, reason)


def _write_artifacts(sink: Sink, reader: ObjectReader, task: Task, run_path: str, report: ExportReport) -> None:
    """Every artifact of the run, in the order of its name."""
    taken: set[str] = set()
    for art_name, art in sorted(task.execution.artifacts.items()):
        label = art.key or art_name  # the map key is a hash of the name plus its mode; the artifact's own name is key
        folder = names.unique_name(names.safe_name(label), task.id, taken)
        dir_path = f"{run_path}/artifacts/{folder}"
        chunk, reason, place = _store_address(
            sink, reader, report, task.company, art.uri or "", dir_path, set(), task.id
        )
        meta: dict[str, Any] = {
            "name": label,
            "key": art.key,
            "type": art.type,
            "mode": art.mode,
            "original_address": art.uri or "",
        }
        meta.update(_file_facts(chunk, reason))
        if chunk is None and art.type_data is not None and art.type_data.content_type:
            meta["content_type"] = art.type_data.content_type
        sink.put_bytes(f"{dir_path}/artifact.yaml", _yaml(meta))
        report.count("artifacts")
        _record_failure(report, place or dir_path, reason)


def _write_run_models(
    sink: Sink, reader: ObjectReader, task: Task, models: list[Model], run_path: str, report: ExportReport
) -> None:
    """The models the run read or produced, under the run."""
    referenced = {item.model for item in [*task.models.input, *task.models.output]}
    taken: set[str] = set()
    for model in sorted((m for m in models if m.id in referenced), key=lambda m: (m.name, m.id)):
        folder = names.unique_name(names.safe_name(model.name), model.id, taken)
        _write_model(sink, reader, model, f"{run_path}/models/{folder}", report)


def _write_debug_samples(
    sink: Sink, reader: ObjectReader, company: str, run_path: str, debug_refs: list[dict], report: ExportReport
) -> None:
    """Debug images of the run, named by iteration and file name, under debug-samples/<metric>/<variant>/."""
    taken_by_dir: dict[str, set[str]] = {}
    for ref in debug_refs:
        url = str(ref.get("url") or "")
        dir_path = (
            f"{run_path}/debug-samples/{names.safe_name(str(ref.get('metric', '')))}"
            f"/{names.safe_name(str(ref.get('variant', '')))}"
        )
        taken = taken_by_dir.setdefault(dir_path, set())
        ident = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
        _, reason, place = _store_address(
            sink, reader, report, company, url, dir_path, taken, ident, prefix=f"{ref.get('iter', 0)}_"
        )
        if not reason:
            report.count("debug_samples")
        _record_failure(report, place or dir_path, reason)


def export_run_files(
    sink: Sink,
    reader: ObjectReader,
    run_path: str,
    task: Task,
    models: list[Model],
    debug_refs: list[dict],
    report: ExportReport,
) -> None:
    """Write the artifacts, the referenced models and the debug samples of one run under run_path."""
    _write_artifacts(sink, reader, task, run_path, report)
    _write_run_models(sink, reader, task, models, run_path, report)
    _write_debug_samples(sink, reader, task.company, run_path, debug_refs, report)


def export_project_models(
    sink: Sink, reader: ObjectReader, project_dir: str, models: list[Model], report: ExportReport
) -> None:
    """Write the given models of a project under projects/<project_dir>/models/ (the caller passes those no run uses)."""
    for model in sorted(models, key=lambda m: (m.name, m.id)):
        folder = f"{names.safe_name(model.name)}__{model.id}"
        _write_model(sink, reader, model, f"{names.project_path(project_dir)}/models/{folder}", report)
