"""DVC datasets of the export: the versions that runs used or the newest commit has, read from the dataset bucket.

A DVC version is a listing (``<md5>.dir``, JSON of relpath and md5 per file); each file is an object named by its md5.
Objects are written once under ``.store/md5-<md5>``; each version links its files under ``data/``. A version that
cannot be read is skipped with a reason, and one missing or short object skips only that file.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

import yaml

from apiserver.bll.repository_storage import BUCKET
from apiserver.export.errors import DatastoreUnreachable, ExportIntegrityError
from apiserver.export.names import dataset_dir, safe_name
from apiserver.export.objects import ObjectReader
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink
from apiserver.export.used import datasets_used, strip_userinfo

DIR_SUFFIX = ".dir"
HEX32 = re.compile(r"[0-9a-f]{32}")
STORAGE_LFS = "lfs"
STORAGE_S3 = "s3"
VERSION_INFO_FIELDS = ("date", "message", "samples", "splits")


@dataclass(frozen=True)
class UsedVersion:
    """What the runs that used one commit of a dataset recorded: its DVC hash, the runs, and the storage kind."""

    content_hash: str
    runs: tuple[str, ...]
    storage: str


def parse_dvc_hash(h: str) -> tuple[bool, str]:
    """(the .dir suffix is present, the 32 hex md5 of the hash); any other form raises ValueError."""
    directory = h.endswith(DIR_SUFFIX)
    md5 = h[: -len(DIR_SUFFIX)] if directory else h
    if HEX32.fullmatch(md5) is None:
        raise ValueError(f"not a DVC md5 hash: {h!r}")
    return directory, md5


def dvc_key(prefix_key: str, md5: str, directory: bool) -> str:
    """The object key of a DVC file (or of its listing, with directory=True) under the dataset's prefix."""
    return f"{prefix_key}/files/md5/{md5[:2]}/{md5[2:]}{DIR_SUFFIX if directory else ''}"


def read_listing(reader: ObjectReader, bucket: str, prefix_key: str, h: str) -> list[tuple[str, str]]:
    """The (relpath, md5) entries of a version's listing. A hash without the .dir suffix names its listing by md5.

    A missing listing raises FileNotFoundError; a listing that is not a list of relpath and md5 raises ValueError.
    """
    _, md5 = parse_dvc_hash(h)
    stream = reader.open(bucket, dvc_key(prefix_key, md5, True))
    try:
        data = stream.read()
    finally:
        stream.close()
    try:
        entries = json.loads(data)
    except ValueError as err:
        raise ValueError(f"the listing is not JSON: {err}") from err
    if not isinstance(entries, list) or not all(
        isinstance(e, dict) and isinstance(e.get("md5"), str) and isinstance(e.get("relpath"), str) for e in entries
    ):
        raise ValueError("the listing is not a list of relpath and md5 entries")
    return [(e["relpath"], e["md5"]) for e in entries]


def _value(item: object) -> str:
    """The value of a hyperparameter item: a plain dict with a value, or a ParamsItem."""
    if isinstance(item, dict):
        value = item.get("value", "")
    else:
        value = getattr(item, "value", "")
    return "" if value is None else str(value)


def versions_used(tasks) -> dict[str, dict[str, UsedVersion]]:
    """repository URL -> commit -> what the runs recorded for it, from the Datasets section of each task.

    The hash is the first non-empty one recorded for the commit; runs are listed in the order of tasks.
    """
    found: dict[str, dict[str, UsedVersion]] = {}
    for task in tasks:
        hyperparams = getattr(task, "hyperparams", None) or {}
        section = hyperparams.get("Datasets") or {}
        plain = {"Datasets": {name: {"value": _value(item)} for name, item in section.items()}}
        for entry in datasets_used(plain):
            url, commit = entry["repo"], entry["commit"]
            if not url or not commit:
                continue
            commits = found.setdefault(url, {})
            current = commits.get(commit)
            runs = (current.runs if current else ()) + (task.id,)
            content_hash = (current.content_hash if current else "") or entry["content_hash"]
            storage = (current.storage if current else "") or entry["storage"]
            commits[commit] = UsedVersion(content_hash=content_hash, runs=runs, storage=storage)
    return found


def key_of(url: str) -> str:
    """host/path in lower case, the same for https, ssh and scp-style spellings of one repository."""
    text = strip_userinfo(url.strip())
    if "://" in text:
        text = text.split("://", 1)[1]
    else:
        text = re.sub(r"^[^@/]+@", "", text)
        head, sep, rest = text.partition("/")
        if ":" in head:
            head = head.replace(":", "/", 1)
        text = head + sep + rest
    return text.rstrip("/").removesuffix(".git").lower()


def _relpath_ok(relpath: str) -> bool:
    """True for a relative path that stays under data/: no empty, '.' or '..' segment, no leading slash or NUL."""
    if not relpath or relpath.startswith("/") or "\0" in relpath:
        return False
    return all(part not in ("", ".", "..") for part in relpath.split("/"))


def _info_yaml(repository, name: str, storage: str) -> bytes:
    """dataset-info.yaml: where the dataset lives and how it is stored; no credential."""
    owner, _, repo = repository.path.rpartition("/")
    data = {
        "name": name,
        "reference": repository.reference or "",
        "storage": storage,
        "repository": {
            "url": f"https://{repository.host}/{repository.path}",
            "host": repository.host,
            "owner": owner,
            "repo": repo,
        },
    }
    return yaml.safe_dump(data, sort_keys=True).encode("utf-8")


def _version_yaml(commit: str, content_hash: str, runs: tuple[str, ...], info: dict | None) -> bytes:
    """version.yaml: the commit, the hash, the runs that used it, and the version info when there is some."""
    data: dict = {"commit": commit, "hash": content_hash, "runs": list(runs)}
    for field in VERSION_INFO_FIELDS:
        if info is not None and info.get(field) is not None:
            data[field] = info[field]
    return yaml.safe_dump(data, sort_keys=True).encode("utf-8")


class _Export:
    """One dataset's export: its sink and reader, the callables that read git, and the objects that failed so far."""

    def __init__(
        self,
        sink: Sink,
        reader: ObjectReader,
        report: ExportReport,
        name: str,
        url: str,
        prefix_key: str,
        resolve_via_git: Callable[[str, str], str | None],
        version_info: Callable[[str, str], dict | None],
    ) -> None:
        self.sink = sink
        self.reader = reader
        self.report = report
        self.name = name
        self.url = url
        self.prefix_key = prefix_key
        self.resolve_via_git = resolve_via_git
        self.version_info = version_info
        self.failed: dict[str, str] = {}

    def store(self, md5: str) -> str:
        """Store the DVC object md5 once and return the store key, or "" with the failure recorded in self.failed."""
        store_key = f"md5-{md5}"
        if self.sink.has_object(store_key):
            return store_key
        if md5 in self.failed:
            return ""
        key = dvc_key(self.prefix_key, md5, False)
        try:
            size = self.reader.size(BUCKET, key)
            stream = self.reader.open(BUCKET, key)
            try:
                self.sink.put_object(store_key, size, stream)
            finally:
                stream.close()
        except FileNotFoundError:
            self.failed[md5] = "the object is missing from the dataset bucket"
        except ExportIntegrityError as err:
            self.failed[md5] = str(err)
        if md5 in self.failed:
            return ""
        return store_key

    def git_hash(self, commit: str) -> str:
        """The DVC hash data.dvc records at commit, or "" when git cannot give one."""
        return self.resolve_via_git(self.url, commit) or ""

    def listing(self, commit: str, is_newest: bool, used_hash: str) -> tuple[str, list[tuple[str, str]]] | str:
        """(hash, entries) of the first source that gives a usable listing, or the reason none did.

        The newest commit asks git first and then the hash a run recorded; any other commit uses the run's hash first.
        """
        reason = "its hash could not be resolved"
        order = ("git", "run") if is_newest else ("run", "git")
        for source in order:
            candidate = self.git_hash(commit) if source == "git" else used_hash
            if not candidate:
                continue
            try:
                parse_dvc_hash(candidate)
                entries = read_listing(self.reader, BUCKET, self.prefix_key, candidate)
            except FileNotFoundError:
                reason = f"no DVC listing exists for hash {candidate}"
                continue
            except ValueError as err:
                reason = f"the DVC listing of hash {candidate} is not usable: {err}"
                continue
            problem = _listing_problem(entries)
            if problem:
                reason = f"the DVC listing of hash {candidate} is not usable: {problem}"
                continue
            return candidate, entries
        return reason


def _listing_problem(entries: list[tuple[str, str]]) -> str:
    """Why a listing cannot be written as it is, or "" when every entry is a safe path with a valid md5."""
    seen: set[str] = set()
    for relpath, md5 in entries:
        if not _relpath_ok(relpath):
            return f"unsafe path {relpath!r}"
        if relpath in seen:
            return f"duplicate path {relpath!r}"
        if HEX32.fullmatch(md5) is None:
            return f"invalid md5 for {relpath!r}"
        seen.add(relpath)
    return ""


def _export_version(
    ex: _Export, base: str, commit: str, is_newest: bool, used: UsedVersion | None, storage: str
) -> None:
    """Write one version: its data links when it is a DVC dataset, and its version.yaml."""
    item = f"dataset {ex.name} version {commit}"
    version_dir = f"{base}/versions/{safe_name(commit)}"
    used_hash = used.content_hash if used else ""
    runs = used.runs if used else ()
    content_hash = used_hash
    if storage != STORAGE_LFS:
        found = ex.listing(commit, is_newest, used_hash)
        if isinstance(found, str):
            ex.report.skip(item, found)
            return
        content_hash, entries = found
        for relpath, md5 in entries:
            store_key = ex.store(md5)
            if not store_key:
                ex.report.skip(f"{item} file {relpath}", ex.failed[md5])
                continue
            try:
                ex.sink.link(f"{version_dir}/data/{relpath}", store_key)
            except ValueError as err:
                ex.report.skip(f"{item} file {relpath}", str(err))
                continue
            ex.report.count("dataset_files")
            ex.report.count("files")
    info = ex.version_info(ex.url, commit)
    ex.sink.put_bytes(f"{version_dir}/version.yaml", _version_yaml(commit, content_hash, runs, info))
    ex.report.count("dataset_versions")


def _export_dataset(
    sink,
    reader: ObjectReader,
    company: str,
    repository,
    versions: dict[str, dict[str, UsedVersion]],
    newest_commit_of: Callable[[str], str | None],
    resolve_via_git: Callable[[str, str], str | None],
    version_info: Callable[[str, str], dict | None],
    report: ExportReport,
) -> None:
    """Write one dataset: its dataset-info.yaml, and each version the runs used or the newest commit has."""
    name = repository.reference or repository.name
    url = f"https://{repository.host}/{repository.path}"
    used = versions.get(key_of(url), {})
    sorted_used = sorted(used.items())
    storage = next((v.storage for _, v in sorted_used if v.storage), "") or STORAGE_S3
    folder = dataset_dir(name)
    base = f"datasets/{folder}"
    sink.put_bytes(f"{base}/dataset-info.yaml", _info_yaml(repository, name, storage))
    report.count("datasets")
    newest = newest_commit_of(url)
    if newest is None:
        report.skip(f"dataset {name}: newest commit", "the newest commit could not be read")
    commits = sorted({commit for commit, _ in sorted_used} | ({newest} if newest else set()))
    ex = _Export(sink, reader, report, name, url, f"{company}/{repository.path}", resolve_via_git, version_info)
    by_commit = dict(sorted_used)
    for commit in commits:
        try:
            _export_version(ex, base, commit, commit == newest, by_commit.get(commit), storage)
        except DatastoreUnreachable:
            raise
        except Exception as err:  # one version that cannot be read must not cost the other versions
            report.skip(f"dataset {name} version {commit}", f"{type(err).__name__}: {err}")


def export_datasets(
    sink: Sink,
    reader: ObjectReader,
    company: str,
    repositories,
    versions: dict[str, dict[str, UsedVersion]],
    newest_commit_of: Callable[[str], str | None],
    resolve_via_git: Callable[[str, str], str | None],
    version_info: Callable[[str, str], dict | None],
    report: ExportReport,
) -> None:
    """Write every dataset repository of the company (role dataset) with the versions its runs used.

    newest_commit_of(url) gives the default branch's head (None when it cannot be read); resolve_via_git(url, commit)
    gives the DVC hash that data.dvc records at a commit (None when it cannot be read); version_info(url, commit)
    gives the date, message, samples and splits of a commit (None when unknown). DatastoreUnreachable is not caught.
    """
    index: dict[str, dict[str, UsedVersion]] = {}
    for url, commits in versions.items():
        bucket = index.setdefault(key_of(url), {})
        for commit, used in commits.items():
            bucket.setdefault(commit, used)
    taken: set[str] = set()
    for repository in repositories:
        if "dataset" not in (repository.roles or []):
            continue
        name = repository.reference or repository.name
        if dataset_dir(name) in taken:
            report.skip(f"dataset {name}", "another dataset has the same folder")
            continue
        taken.add(dataset_dir(name))
        _export_dataset(
            sink, reader, company, repository, index, newest_commit_of, resolve_via_git, version_info, report
        )
