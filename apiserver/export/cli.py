"""The export command: wires the readers to the writers, runs the sections and reports.

``python -m apiserver.export --out FILE|- [--plan] [--with-audit] [--company ID]`` runs inside the API container. It only
reads (MongoDB, Elasticsearch, object storage). Everything it reads comes through ``ExportSources`` so that tests run it
with fakes; ``main`` builds the real sources.

Exit codes: 0 when the archive was written (skipped items are listed in export.yaml and on stderr), 2 when it could not
be written or a datastore could not be reached, or the command was used wrongly.
"""

import argparse
import io
import json
import shutil
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

import yaml
from pymongo import errors as mongo_errors

from apiserver.bll.event.event_common import EventType
from apiserver.database.model.auth import AuthUser
from apiserver.database.model.datachunk import Datachunk, DatachunkState
from apiserver.database.model.model import Model
from apiserver.database.model.project import Project
from apiserver.database.model.repository import Repository
from apiserver.database.model.task.task import Task
from apiserver.export import plan as plan_module
from apiserver.bll.repository_storage import BUCKET as DATASET_BUCKET
from apiserver.export.datasets import dvc_key, export_datasets, key_of, read_listing, versions_used
from apiserver.export.errors import DatastoreUnreachable, ExportIntegrityError
from apiserver.export.names import dataset_dir, named_dir
from apiserver.export.events_metrics import write_log, write_metrics
from apiserver.export.events_plots import debug_refs, write_plots
from apiserver.export.files import export_project_models, export_run_files
from apiserver.export.objects import ObjectReader
from apiserver.export.render_meta import write_audit, write_repositories, write_users
from apiserver.export.readonly import refused_writes, skipping_writes
from apiserver.export.render_runs import dump_yaml, write_project
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink, TarSink

FORMAT_VERSION = 1
NO_PROJECT = "_no_project"
BUCKETS = ["artifact", "model", "debug", "dataset"]
README = Path(__file__).with_name("README.template.md")

EventsReader = Callable[[str, EventType, str], Iterable[dict]]
"""(company, event type, task id) -> the stored events of the task."""


class GitAccess:
    """What the export asks git about one dataset repository. The real one reads through the server's git reader."""

    def newest_commit_of(self) -> str | None:
        """The head of the default branch, or None when it cannot be read."""
        return None

    def resolve_via_git(self, commit: str) -> str | None:
        """The DVC hash data.dvc records at the commit, or None."""
        return None

    def version_info(self, commit: str) -> dict | None:
        """date, message, samples and splits of the commit, or None."""
        return None

    def close(self) -> None:
        """Release what the reader holds (a temporary clone)."""


@dataclass
class ExportSources:
    """Everything the export reads except MongoDB itself (which the models reach through the open connection)."""

    reader: ObjectReader
    events: EventsReader
    companies: Callable[[], list[str]]
    git_for: Callable[[Repository], GitAccess]
    check_buckets: Callable[[], None]
    server_version: str
    api_level: str


@dataclass
class ExportOptions:
    """What the command line asked for."""

    company: str | None = None
    with_audit: bool = False
    plan: bool = False
    as_json: bool = False
    free_bytes: int | None = None
    out: str = "-"


@dataclass
class Outcome:
    """The result of one run: the exit code, the report and the text printed on stderr."""

    code: int
    report: ExportReport
    messages: list[str] = field(default_factory=list)


def stop_creating_indexes() -> None:
    """mongoengine creates a model's collection and indexes on its first query. The export only reads, so none of its
    models may do that: a collection that did not exist is not created, not even empty."""
    from mongoengine.base.common import _document_registry

    for model in list(_document_registry.values()):
        meta = getattr(model, "_meta", None)
        if meta is not None:
            meta["auto_create_index"] = False


def utc_now() -> datetime:
    """The current time in UTC."""
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pick_company(companies: list[str], wanted: str | None) -> tuple[str | None, str]:
    """(company id, "") or (None, message) when the choice is missing, unknown or empty."""
    if wanted:
        if wanted not in companies:
            return None, f"company {wanted!r} does not exist; the stack has: {', '.join(sorted(companies)) or 'none'}"
        return wanted, ""
    if len(companies) == 1:
        return companies[0], ""
    if not companies:
        return None, "the stack has no company"
    return None, f"the stack has {len(companies)} companies; choose one with --company: {', '.join(sorted(companies))}"


def _guard(report: ExportReport, item: str, work: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run one part of the export. A store that cannot be reached ends the export; any other failure of this part is a
    skipped item with its reason, so one bad document never costs the rest of the archive."""
    try:
        return work(*args, **kwargs)
    except DatastoreUnreachable:
        raise
    except (mongo_errors.ConnectionFailure, mongo_errors.ServerSelectionTimeoutError, mongo_errors.AutoReconnect) as ex:
        raise DatastoreUnreachable(f"MongoDB cannot be reached: {ex}") from ex
    except (FileNotFoundError, ExportIntegrityError) as ex:
        report.skip(item, str(ex) or type(ex).__name__)
    except OSError:
        raise
    except Exception as ex:  # one run or section failed: record it and go on (AC-18)
        report.skip(item, f"{type(ex).__name__}: {ex}")
    return None


def _projects_with_tasks(company: str) -> Iterator[tuple[Project, list[Task]]]:
    """Every project of the company with its runs; runs without a project go to a project named _no_project."""
    ids: set[str] = set()
    for project in Project.objects(company=company).order_by("name"):
        ids.add(project.id)
        yield project, list(Task.objects(company=company, project=project.id).order_by("created"))
    orphans = [t for t in Task.objects(company=company).order_by("created") if not t.project or t.project not in ids]
    if orphans:
        placeholder = Project(id=NO_PROJECT, name=NO_PROJECT, company=company, description="runs without a project")
        yield placeholder, orphans


def _referenced_models(task: Task) -> list[str]:
    models = task.models
    return [item.model for item in [*(models.input or []), *(models.output or [])]] if models else []


def _export_run(ctx: ExportSources, company: str, sink: Sink, report: ExportReport, task: Task, path: str) -> None:
    """Metrics, log, plots and files of one run. Each step stands alone: one that fails is a skipped item and the
    other steps of the run are still written."""
    events = ctx.events
    label = f"run {task.id}"
    _guard(
        report,
        f"{label}: metrics",
        lambda: write_metrics(
            sink,
            path,
            events(company, EventType.metrics_scalar, task.id),
            events(company, EventType.metrics_vector, task.id),
            report,
        ),
    )
    _guard(report, f"{label}: log", lambda: write_log(sink, path, events(company, EventType.task_log, task.id), report))
    _guard(
        report,
        f"{label}: plots",
        lambda: write_plots(sink, path, events(company, EventType.metrics_plot, task.id), report),
    )
    refs = _guard(
        report, f"{label}: debug images", lambda: debug_refs(events(company, EventType.metrics_image, task.id))
    )
    ids = _referenced_models(task)
    models = list(Model.objects(company=company, id__in=ids)) if ids else []
    _guard(report, f"{label}: files", export_run_files, sink, ctx.reader, path, task, models, refs or [], report)


def _export_projects(ctx: ExportSources, company: str, sink: Sink, report: ExportReport, users: dict[str, str]) -> None:
    taken: set[str] = set()
    folders = {
        key_of(f"https://{repository.host}/{repository.path}"): dataset_dir(repository.reference or repository.name)
        for repository in Repository.objects(company=company, roles="dataset")
    }
    for project, tasks in _projects_with_tasks(company):
        project_dir = named_dir(project.name, project.id, taken)
        written = _guard(
            report,
            f"project {project.id}",
            write_project,
            sink,
            project,
            tasks,
            users,
            report,
            project_dir=project_dir,
            dataset_folders=folders,
        )
        if written is None:
            continue
        for task in tasks:
            if task.id in written:
                _guard(report, f"run {task.id}", _export_run, ctx, company, sink, report, task, written[task.id])
        used = {mid for task in tasks for mid in _referenced_models(task)}
        free = [m for m in Model.objects(company=company, project=project.id) if m.id not in used]
        _guard(
            report,
            f"models of project {project.id}",
            export_project_models,
            sink,
            ctx.reader,
            project_dir,
            free,
            report,
        )


def _all_runs_light(company: str) -> Iterable[Task]:
    """The runs with only the fields the repository and dataset sections read."""
    return Task.objects(company=company).only("id", "project", "script.repository", "script.version_num", "hyperparams")


def _export_datasets(ctx: ExportSources, company: str, sink: Sink, report: ExportReport) -> None:
    repositories = list(Repository.objects(company=company, roles="dataset"))
    access: dict[str, GitAccess] = {}
    by_url: dict[str, GitAccess] = {}
    try:
        for repository in repositories:
            url = f"https://{repository.host}/{repository.path}"
            access[repository.id] = by_url[url] = ctx.git_for(repository)
        export_datasets(
            sink,
            ctx.reader,
            company,
            repositories,
            versions_used(_all_runs_light(company)),
            newest_commit_of=lambda url: by_url[url].newest_commit_of() if url in by_url else None,
            resolve_via_git=lambda url, commit: by_url[url].resolve_via_git(commit) if url in by_url else None,
            version_info=lambda url, commit: by_url[url].version_info(commit) if url in by_url else None,
            report=report,
        )
    finally:
        for handle in access.values():
            handle.close()


def run_export(
    ctx: ExportSources,
    options: ExportOptions,
    sink_factory: Callable[[str], Sink],
    now: Callable[[], datetime] = utc_now,
) -> Outcome:
    """Run the export into the sink the factory builds for the archive's top folder name."""
    report = ExportReport()
    outcome = Outcome(0, report)
    company, message = pick_company(ctx.companies(), options.company)
    if company is None:
        outcome.code = report.exit_code(True)
        outcome.messages.append(message)
        return outcome
    started = now()
    sink = sink_factory(f"cairnml-export-{started.strftime('%Y%m%dT%H%M%SZ')}")
    try:
        ctx.check_buckets()
        users = {u.id: u.name for u in AuthUser.objects(company=company)}
        sink.put_bytes("README.md", README.read_bytes())
        _guard(report, "users", lambda: write_users(sink, company, report))
        _export_projects(ctx, company, sink, report, users)
        _guard(report, "repositories", lambda: write_repositories(sink, company, _all_runs_light(company), report))
        if options.with_audit:
            _guard(report, "audit", lambda: write_audit(sink, company, report))
        _guard(report, "datasets", lambda: _export_datasets(ctx, company, sink, report))
        info = {
            "format_version": FORMAT_VERSION,
            "server_version": ctx.server_version,
            "api_level": ctx.api_level,
            "company": company,
            "with_audit": options.with_audit,
            "started": _iso(started),
            "ended": _iso(now()),
            **report.to_dict(),
        }
        sink.put_bytes("export.yaml", dump_yaml(info))
        sink.close()
    except DatastoreUnreachable as ex:
        outcome.code = report.exit_code(True)
        outcome.messages.append(f"export stopped: {ex}")
        return outcome
    skipped = report.to_dict()["skipped"]
    outcome.messages.append(
        f"export written; {len(skipped)} item(s) skipped" + (" (see export.yaml)" if skipped else "")
    )
    return outcome


def plan_export(ctx: ExportSources, options: ExportOptions) -> tuple[Outcome, plan_module.Plan | None]:
    """Count what an export would write and how much space it needs; nothing is written."""
    report = ExportReport()
    outcome = Outcome(0, report)
    company, message = pick_company(ctx.companies(), options.company)
    if company is None:
        outcome.code = report.exit_code(True)
        outcome.messages.append(message)
        return outcome, None
    try:
        ctx.check_buckets()
        counts = {
            "projects": Project.objects(company=company).count(),
            "runs": Task.objects(company=company).count(),
            "users": AuthUser.objects(company=company).count(),
            "repositories": Repository.objects(company=company).count(),
        }
        chunks = (
            (c.sha256, c.size)
            for c in Datachunk.objects(company=company, state=DatachunkState.stored).only("sha256", "size")
        )
        dvc = list(_dvc_objects(ctx, company))
        estimate = plan_module.estimate(counts, chunks, dvc)
    except DatastoreUnreachable as ex:
        outcome.code = report.exit_code(True)
        outcome.messages.append(f"plan stopped: {ex}")
        return outcome, None
    except (mongo_errors.ConnectionFailure, mongo_errors.ServerSelectionTimeoutError) as ex:
        outcome.code = report.exit_code(True)
        outcome.messages.append(f"plan stopped: MongoDB cannot be reached: {ex}")
        return outcome, None
    if options.free_bytes is not None:
        refusal = plan_module.check_space(estimate, options.free_bytes)
        if refusal:
            outcome.code = report.exit_code(True)
            outcome.messages.append(refusal)
    return outcome, estimate


def _dvc_objects(ctx: ExportSources, company: str) -> Iterator[tuple[str, int]]:
    """(md5, size) of every DVC object of the versions the export will write: those the runs recorded and the newest
    commit of each dataset. Versions that cannot be read are left out, as the export leaves them out."""
    used = versions_used(_all_runs_light(company))
    seen: set[str] = set()
    for repository in Repository.objects(company=company, roles="dataset"):
        url = f"https://{repository.host}/{repository.path}"
        wanted = {
            version.content_hash
            for recorded_url, commits in used.items()
            if key_of(recorded_url) == key_of(url)
            for version in commits.values()
            if version.content_hash
        }
        git = ctx.git_for(repository)
        try:
            newest = git.newest_commit_of()
            newest_hash = git.resolve_via_git(newest) if newest else None
        finally:
            git.close()
        if newest_hash:
            wanted.add(newest_hash)
        prefix = f"{company}/{repository.path}"
        for content_hash in sorted(wanted):
            try:
                entries = read_listing(ctx.reader, DATASET_BUCKET, prefix, content_hash)
            except (ValueError, FileNotFoundError):
                continue
            for _, md5 in entries:
                if md5 in seen:
                    continue
                seen.add(md5)
                try:
                    yield md5, ctx.reader.size(DATASET_BUCKET, dvc_key(prefix, md5, False))
                except FileNotFoundError:
                    continue


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m apiserver.export", description="Export the server as plain files.")
    parser.add_argument("--out", default="-", help="the .tar.gz to write, or - for standard output (default)")
    parser.add_argument(
        "--plan", action="store_true", help="print what the export would hold and its size; write nothing"
    )
    parser.add_argument("--json", action="store_true", help="with --plan: print the numbers as JSON")
    parser.add_argument(
        "--free-bytes", type=int, default=None, help="with --plan: refuse when this is too little space"
    )
    parser.add_argument("--with-audit", action="store_true", help="include the audit log")
    parser.add_argument("--company", default=None, help="the company to export (needed when the stack has several)")
    return parser


def options_from(argv: list[str] | None) -> ExportOptions:
    args = build_parser().parse_args(argv)
    return ExportOptions(
        company=args.company,
        with_audit=args.with_audit,
        plan=args.plan,
        as_json=args.json,
        free_bytes=args.free_bytes,
        out=args.out,
    )


def print_outcome(outcome: Outcome, stream=None) -> None:
    stream = stream or sys.stderr
    for line in outcome.messages:
        print(line, file=stream)
    for item in outcome.report.to_dict()["skipped"]:
        print(f"skipped: {item['item']}: {item['reason']}", file=stream)


def execute(ctx: ExportSources, options: ExportOptions, stdout: BinaryIO | None = None, text_out=None) -> int:
    """Run the command for the given options and sources; returns the exit code."""
    with refused_writes():  # AC-17: nothing the export calls may write to MongoDB
        return _execute(ctx, options, stdout, text_out)


def _execute(ctx: ExportSources, options: ExportOptions, stdout: BinaryIO | None, text_out) -> int:
    text_out = text_out or sys.stdout
    if options.plan:
        outcome, estimate = plan_export(ctx, options)
        if estimate is not None:
            if options.as_json:
                print(
                    json.dumps({"counts": estimate.counts, "bytes_deduplicated": estimate.bytes_deduplicated}),
                    file=text_out,
                )
            else:
                print(plan_module.format_plan(estimate), file=text_out)
        print_outcome(outcome)
        return outcome.code
    if options.out != "-" and Path(options.out).exists():
        print(f"{options.out} exists; the export never overwrites a file", file=sys.stderr)
        return 2
    if options.out != "-":
        # the free space of the target's folder, as export.sh checks it for a stream; nothing is written when too small
        try:
            free = shutil.disk_usage(Path(options.out).resolve().parent).free
        except OSError as ex:
            print(f"the archive cannot be written: {ex}", file=sys.stderr)
            return 2
        refused, _ = plan_export(ctx, replace(options, plan=True, free_bytes=free))
        if refused.code:
            print_outcome(refused)
            return refused.code
    target: BinaryIO | None = None
    try:
        target = stdout if options.out == "-" else open(options.out, "xb")
        assert target is not None
        outcome = run_export(ctx, options, lambda top: TarSink(target, top))
    except OSError as ex:
        print(f"the archive cannot be written: {ex}", file=sys.stderr)
        return _drop_partial(options, 2)
    finally:
        if target is not None and options.out != "-":
            target.close()
    print_outcome(outcome)
    return _drop_partial(options, outcome.code)


def _drop_partial(options: ExportOptions, code: int) -> int:
    """A file that was being written is removed when the export did not complete; the code is returned unchanged."""
    if code != 0 and options.out != "-":
        Path(options.out).unlink(missing_ok=True)
    return code


# ---- the real sources -------------------------------------------------------------------------------------------


class _ServerGit(GitAccess):
    """git access for one dataset repository through the server's reader and the repository's credential."""

    def __init__(self, repository: Repository) -> None:
        from apiserver.bll import repository_registry
        from apiserver.idp.git_reader import HISTORY
        from apiserver.idp.github import GitHubError
        from apiserver.apierrors import errors

        self._repo = repository
        self._history = HISTORY
        self._git_errors = (GitHubError, errors.bad_request.ValidationError)
        self._reader = None
        self._unavailable = False
        try:
            with skipping_writes():  # it saves a cached answer and a last-used time: not in an export
                self._reader = repository_registry.reader_for(repository, repository.owner)
        except self._git_errors:
            self._unavailable = True

    def _ask(self, work: Callable[[Any], Any]) -> Any:
        if self._unavailable or self._reader is None:
            return None
        try:
            with skipping_writes():
                return work(self._reader)
        except self._git_errors:
            self._unavailable = True
            return None
        except (yaml.YAMLError, KeyError, IndexError, TypeError, AttributeError, ValueError):
            return None  # what git gave for this one commit is not usable: no answer, the others are still asked

    def newest_commit_of(self) -> str | None:
        return self._ask(lambda reader: reader.default_branch_head(self._repo.path)[1])

    def resolve_via_git(self, commit: str) -> str | None:
        def read(reader):
            raw = reader.read_file(self._repo.path, "data.dvc", commit)
            if not raw:
                return None
            outs = (yaml.safe_load(raw) or {}).get("outs") or []
            return outs[0].get("md5") if outs and isinstance(outs[0], dict) else None

        return self._ask(read)

    def version_info(self, commit: str) -> dict | None:
        from apiserver.bll import dataset_versions

        def read(reader):
            entry = next(
                (c for c in reader.list_commits(self._repo.path, "", self._history) if c["sha"] == commit), None
            )
            found = dataset_versions.versions_of(reader, self._repo.path, [entry or {"sha": commit}])
            return found[0] if found else None

        return self._ask(read)

    def close(self) -> None:
        if self._reader is not None:
            self._reader.close()


def real_sources() -> ExportSources:
    """Open the server's own connections: MongoDB, Elasticsearch and object storage."""
    from apiserver.bll import datachunks
    from apiserver.database import db
    from apiserver.database.model.company import Company
    from apiserver.es_factory import es_factory
    from apiserver.export.events_es import iter_task_events
    from apiserver.export.objects import S3Reader
    from apiserver.service_repo import API_VERSION
    from apiserver.version import __version__

    db.initialize()
    stop_creating_indexes()
    es = es_factory.connect("events")
    s3 = S3Reader(datachunks._internal())
    return ExportSources(
        reader=s3,
        events=lambda company, kind, task_id: iter_task_events(es, company, kind, task_id),
        companies=lambda: [c.id for c in Company.objects().only("id")],
        git_for=_ServerGit,
        check_buckets=lambda: s3.check_buckets(BUCKETS),
        server_version=__version__,
        api_level=API_VERSION,
    )


def main(argv: list[str] | None = None, real_stdout: BinaryIO | None = None) -> int:
    """The command. ``real_stdout`` is the process's true standard output (see __main__.py): the archive, or the plan
    text, goes there; everything else is written to stderr."""
    options = options_from(argv)
    stdout = real_stdout
    try:
        ctx = real_sources()
        text_out = io.TextIOWrapper(stdout, encoding="utf-8", write_through=True) if options.plan and stdout else None
        code = execute(ctx, options, stdout=stdout, text_out=text_out)
    except DatastoreUnreachable as ex:
        print(f"export stopped: {ex}", file=sys.stderr)
        code = 2
    except (mongo_errors.ConnectionFailure, mongo_errors.ServerSelectionTimeoutError) as ex:
        print(f"export stopped: MongoDB cannot be reached: {ex}", file=sys.stderr)
        code = 2
    except Exception as ex:  # a bug: still end with the documented code, and say what it was
        print(f"export stopped by an unexpected error: {type(ex).__name__}: {ex}", file=sys.stderr)
        code = 2
    finally:
        if stdout is not None:
            stdout.flush()
    return code
