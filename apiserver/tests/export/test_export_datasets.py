"""DVC datasets of the export: listings, object store, versions, skips and fatal errors (datasets.py)."""

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from apiserver.database.model.repository import Repository
from apiserver.database.model.task.task import ParamsItem
from apiserver.export.datasets import (
    UsedVersion,
    dvc_key,
    export_datasets,
    parse_dvc_hash,
    read_listing,
    versions_used,
)
from apiserver.export.errors import DatastoreUnreachable
from apiserver.export.report import ExportReport
from apiserver.export.sinks import DirectorySink
from apiserver.tests.db import ensure_db
from apiserver.tests.export_support import FakeObjectReader, dvc_version, new_id

BUCKET = "dataset"
PATH = "acme/ds"
ALPHA = b"alpha\n"
BETA = b"beta\n"
GAMMA = b"gamma\n"
DELTA = b"delta\n"


@pytest.fixture(autouse=True)
def _db():
    ensure_db()


def url_of(path: str = PATH) -> str:
    return f"https://github.com/{path}"


def dataset_repo(company: str, reference: str = "", path: str = PATH) -> Repository:
    """A saved dataset repository of a fresh company, so that no test sees another test's records."""
    return Repository(
        id=new_id(),
        company=company,
        key=f"github.com/{path}",
        host="github.com",
        path=path,
        name=path.rsplit("/", 1)[-1],
        reference=reference,
        roles=["dataset"],
        owner="admin",
    ).save()


def build(company: str, versions: dict[str, dict[str, bytes]], path: str = PATH) -> tuple[FakeObjectReader, dict]:
    """A bucket holding the DVC objects of each version (commit -> files), and the hash of each version."""
    objects: dict[tuple[str, str], bytes] = {}
    hashes: dict[str, str] = {}
    for commit, files in versions.items():
        stored, digest = dvc_version(f"{company}/{path}", files)
        objects.update({(BUCKET, key): data for key, data in stored.items()})
        hashes[commit] = digest
    return FakeObjectReader(objects), hashes


def used(content_hash: str = "", runs: tuple[str, ...] = ("run-1",), storage: str = "s3") -> UsedVersion:
    return UsedVersion(content_hash=content_hash, runs=runs, storage=storage)


def export(
    tmp_path: Path,
    company: str,
    repos: list[Repository],
    reader,
    versions: dict,
    newest: dict[str, str | None] | None = None,
    git: dict[str, str] | None = None,
    info: dict | None = None,
) -> tuple[Path, dict]:
    """Run export_datasets into a DirectorySink; newest and git map a commit to what it returns."""
    root = tmp_path / "out"
    sink = DirectorySink(root)
    report = ExportReport()
    newest = newest or {}
    git = git or {}
    info = info or {}
    export_datasets(
        sink,
        reader,
        company,
        repos,
        versions,
        newest_commit_of=lambda url: newest.get(url, None),
        resolve_via_git=lambda url, commit: git.get(commit),
        version_info=lambda url, commit: info.get(commit),
        report=report,
    )
    sink.close()
    return root, report.to_dict()


def version_dir(root: Path, commit: str, ref: str = "ds") -> Path:
    return root / "datasets" / ref / "versions" / commit


def resolved_links(root: Path) -> list[tuple[str, str]]:
    """(link path, store name) for every data link; asserts each link resolves to content named by its md5."""
    found = []
    for link in sorted((root / "datasets").rglob("*")):
        if not link.is_symlink() or "/data/" not in str(link):
            continue
        target = link.resolve()
        assert target.is_file(), f"{link} does not resolve"
        assert target.parent == (root / ".store").resolve()
        assert hashlib.md5(target.read_bytes()).hexdigest() == target.name[len("md5-") :]
        found.append((str(link.relative_to(root)), target.name))
    return found


def test_parse_dvc_hash_accepts_listing_and_plain_md5():
    md5 = "c1c5f650bc2e2012cb55a95976f37a26"
    assert parse_dvc_hash(f"{md5}.dir") == (True, md5)
    assert parse_dvc_hash(md5) == (False, md5)


@pytest.mark.parametrize("bad", ["", ".dir", "abc.dir", "G" * 32, "C1C5F650BC2E2012CB55A95976F37A26"])
def test_parse_dvc_hash_refuses_anything_else(bad):
    with pytest.raises(ValueError):
        parse_dvc_hash(bad)


def test_dvc_key_puts_the_listing_under_the_same_scheme():
    md5 = "9f9f90dbe3e5ee1218c86b8839db1995"
    assert dvc_key("c/o/n", md5, False) == "c/o/n/files/md5/9f/9f90dbe3e5ee1218c86b8839db1995"
    assert dvc_key("c/o/n", md5, True) == "c/o/n/files/md5/9f/9f90dbe3e5ee1218c86b8839db1995.dir"


def test_read_listing_reads_the_dir_object_of_a_plain_md5():
    company = new_id()
    reader, hashes = build(company, {"v": {"a.txt": ALPHA, "b.txt": BETA}})
    plain = hashes["v"][: -len(".dir")]
    assert read_listing(reader, BUCKET, f"{company}/{PATH}", plain) == read_listing(
        reader, BUCKET, f"{company}/{PATH}", hashes["v"]
    )


def test_two_versions_sharing_two_of_three_files_store_four_objects(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(
        company,
        {
            "c1": {"a.txt": ALPHA, "b.txt": BETA, "sub/c.txt": GAMMA},
            "c2": {"a.txt": ALPHA, "b.txt": BETA, "sub/c.txt": DELTA},
        },
    )
    versions = {url_of(): {"c1": used(hashes["c1"]), "c2": used(hashes["c2"])}}
    root, _ = export(tmp_path, company, [repo], reader, versions)
    assert len(list((root / ".store").iterdir())) == 4
    links = resolved_links(root)
    assert len(links) == 6
    assert {name for _, name in links} == {f"md5-{hashlib.md5(d).hexdigest()}" for d in (ALPHA, BETA, GAMMA, DELTA)}


def test_two_equal_files_in_one_version_are_one_object_and_two_links(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA, "copy.txt": ALPHA, "b.txt": BETA}})
    versions = {url_of(): {"c1": used(hashes["c1"])}}
    root, _ = export(tmp_path, company, [repo], reader, versions)
    assert len(list((root / ".store").iterdir())) == 2
    links = dict(resolved_links(root))
    assert len(links) == 3
    assert links["datasets/ds/versions/c1/data/a.txt"] == links["datasets/ds/versions/c1/data/copy.txt"]


def test_hash_without_dir_suffix_reads_the_listing_of_that_md5(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    versions = {url_of(): {"c1": used(hashes["c1"][: -len(".dir")])}}
    root, report = export(tmp_path, company, [repo], reader, versions, newest={url_of(): "c1"})
    assert [path for path, _ in resolved_links(root)] == ["datasets/ds/versions/c1/data/a.txt"]
    assert report["skipped"] == []


def test_empty_hash_is_resolved_by_git(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    versions = {url_of(): {"c1": used("")}}
    root, report = export(
        tmp_path, company, [repo], reader, versions, newest={url_of(): "c1"}, git={"c1": hashes["c1"]}
    )
    assert [path for path, _ in resolved_links(root)] == ["datasets/ds/versions/c1/data/a.txt"]
    assert report["skipped"] == []


def test_newest_commit_no_run_used_is_resolved_by_git(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c2": {"a.txt": ALPHA, "b.txt": BETA}})
    root, report = export(tmp_path, company, [repo], reader, {}, newest={url_of(): "c2"}, git={"c2": hashes["c2"]})
    assert len(resolved_links(root)) == 2
    assert (version_dir(root, "c2") / "version.yaml").is_file()
    assert report["skipped"] == []


def test_newest_commit_used_by_a_run_falls_back_to_the_run_hash_when_git_gives_none(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c2": {"a.txt": ALPHA}})
    versions = {url_of(): {"c2": used(hashes["c2"])}}
    root, report = export(tmp_path, company, [repo], reader, versions, newest={url_of(): "c2"}, git={})
    assert len(resolved_links(root)) == 1
    assert report["skipped"] == []


def test_version_yaml_carries_the_version_info_fields(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    info = {"c1": {"date": "2026-01-02T03:04:05Z", "message": "first", "samples": 3, "splits": {"train": 2}}}
    versions = {url_of(): {"c1": used(hashes["c1"], runs=("run-a", "run-b"))}}
    root, _ = export(tmp_path, company, [repo], reader, versions, info=info)
    data = yaml.safe_load((version_dir(root, "c1") / "version.yaml").read_text())
    assert data["commit"] == "c1"
    assert data["hash"] == hashes["c1"]
    assert data["runs"] == ["run-a", "run-b"]
    assert data["date"] == "2026-01-02T03:04:05Z"
    assert data["message"] == "first"
    assert data["samples"] == 3
    assert data["splits"] == {"train": 2}


def test_version_yaml_without_version_info_has_no_such_fields(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    root, _ = export(tmp_path, company, [repo], reader, {url_of(): {"c1": used(hashes["c1"])}})
    data = yaml.safe_load((version_dir(root, "c1") / "version.yaml").read_text())
    assert "date" not in data and "samples" not in data


def test_hash_without_listing_is_skipped_with_a_reason(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, _ = build(company, {})
    versions = {url_of(): {"c1": used("0" * 32 + ".dir")}}
    root, report = export(tmp_path, company, [repo], reader, versions, newest={url_of(): "c1"})
    assert not version_dir(root, "c1").exists()
    assert len(report["skipped"]) == 1
    assert "c1" in report["skipped"][0]["item"]
    assert report["skipped"][0]["reason"]
    assert (root / "datasets" / "ds" / "dataset-info.yaml").is_file()


def test_version_whose_hash_cannot_be_resolved_is_skipped_with_a_reason(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, _ = build(company, {})
    versions = {url_of(): {"c1": used("")}}
    root, report = export(tmp_path, company, [repo], reader, versions, newest={url_of(): "c1"})
    assert not version_dir(root, "c1").exists()
    assert len(report["skipped"]) == 1 and report["skipped"][0]["reason"]


def test_newest_commit_that_cannot_be_read_is_skipped_and_other_versions_are_kept(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    versions = {url_of(): {"c1": used(hashes["c1"])}}
    root, report = export(tmp_path, company, [repo], reader, versions, newest={url_of(): None})
    assert version_dir(root, "c1", "ds").is_dir()
    assert {"item": "dataset ds: newest commit", "reason": report["skipped"][0]["reason"]} in report["skipped"]
    assert report["skipped"][0]["reason"]


def test_lfs_dataset_writes_dataset_info_and_version_only(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, _ = build(company, {})
    versions = {url_of(): {"c1": used("", storage="lfs")}}
    root, _ = export(tmp_path, company, [repo], reader, versions, newest={url_of(): "c2"})
    assert (root / "datasets" / "ds" / "dataset-info.yaml").is_file()
    assert (version_dir(root, "c1") / "version.yaml").is_file()
    assert (version_dir(root, "c2") / "version.yaml").is_file()
    assert not (root / ".store").exists()
    assert not list(root.rglob("data"))


@pytest.mark.parametrize("relpath", ["../../evil", "/abs/evil", "a/../../evil", "./x", "a//b"])
def test_listing_path_outside_data_is_never_written(tmp_path, relpath):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {relpath: BETA}})
    versions = {url_of(): {"c1": used(hashes["c1"])}}
    root, report = export(tmp_path, company, [repo], reader, versions)
    assert not (version_dir(root, "c1") / "data").exists()
    assert not any(p.name in ("evil", "x", "b") for p in root.rglob("*"))
    assert report["skipped"] and report["skipped"][0]["reason"]


def test_missing_object_is_skipped_and_the_other_files_and_version_are_written(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA, "b.txt": BETA}})
    beta_md5 = hashlib.md5(BETA).hexdigest()
    del reader.objects[(BUCKET, f"{company}/{PATH}/files/md5/{beta_md5[:2]}/{beta_md5[2:]}")]
    versions = {url_of(): {"c1": used(hashes["c1"])}}
    root, report = export(tmp_path, company, [repo], reader, versions)
    assert [path for path, _ in resolved_links(root)] == ["datasets/ds/versions/c1/data/a.txt"]
    assert (version_dir(root, "c1") / "version.yaml").is_file()
    assert any("b.txt" in item["item"] for item in report["skipped"])
    assert report["counts"]["dataset_versions"] == 1


class ShortObjectReader(FakeObjectReader):
    """Announces the object at short_key three bytes longer than it is, so the sink sees a short stream."""

    def __init__(self, objects: dict, short_key: tuple[str, str]) -> None:
        super().__init__(objects)
        self.short_key = short_key

    def size(self, bucket: str, key: str) -> int:
        extra = 3 if (bucket, key) == self.short_key else 0
        return super().size(bucket, key) + extra


def test_short_object_is_skipped_and_the_rest_of_the_version_is_written(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    plain, hashes = build(company, {"c1": {"a.txt": ALPHA, "b.txt": BETA}})
    short_md5 = hashlib.md5(BETA).hexdigest()
    short_key = (BUCKET, f"{company}/{PATH}/files/md5/{short_md5[:2]}/{short_md5[2:]}")
    reader = ShortObjectReader(plain.objects, short_key)
    versions = {url_of(): {"c1": used(hashes["c1"])}}
    root, report = export(tmp_path, company, [repo], reader, versions, newest={url_of(): "c1"})
    assert [path for path, _ in resolved_links(root)] == ["datasets/ds/versions/c1/data/a.txt"]
    assert report["skipped"] and "b.txt" in report["skipped"][0]["item"]
    assert (version_dir(root, "c1") / "version.yaml").is_file()


def test_datastore_unreachable_propagates(tmp_path):
    class Down(FakeObjectReader):
        def open(self, bucket: str, key: str):
            raise DatastoreUnreachable("object storage is down")

    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    versions = {url_of(): {"c1": used(hashes["c1"])}}
    with pytest.raises(DatastoreUnreachable):
        export(tmp_path, company, [repo], Down(reader.objects), versions)


def test_counts_of_datasets_versions_and_files(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA, "b.txt": BETA}, "c2": {"a.txt": ALPHA}})
    versions = {url_of(): {"c1": used(hashes["c1"]), "c2": used(hashes["c2"])}}
    _, report = export(tmp_path, company, [repo], reader, versions)
    assert report["counts"] == {"datasets": 1, "dataset_versions": 2, "dataset_files": 3, "files": 3}


def test_dataset_info_names_the_repository_and_no_secret(tmp_path):
    company = new_id()
    repo = dataset_repo(company, reference="my-data")
    root, _ = export(tmp_path, company, [repo], FakeObjectReader({}), {})
    text = (root / "datasets" / "my-data" / "dataset-info.yaml").read_text()
    info = yaml.safe_load(text)
    assert info["repository"]["host"] == "github.com"
    assert info["repository"]["owner"] == "acme"
    assert info["repository"]["repo"] == "ds"
    assert info["storage"] == "s3"
    assert "secret" not in text.lower() and "password" not in text.lower()


def test_versions_used_groups_runs_by_repository_and_commit():
    def task(task_id: str, commit: str, content_hash: str) -> SimpleNamespace:
        items = {
            "train/repo": ParamsItem(section="Datasets", name="train/repo", value=url_of()),
            "train/commit": ParamsItem(section="Datasets", name="train/commit", value=commit),
            "train/content_hash": ParamsItem(section="Datasets", name="train/content_hash", value=content_hash),
            "train/storage": ParamsItem(section="Datasets", name="train/storage", value="s3"),
        }
        return SimpleNamespace(id=task_id, hyperparams={"Datasets": items})

    tasks = [task("t1", "c1", "h1.dir"), task("t2", "c1", "h1.dir"), task("t3", "c2", "h2.dir")]
    found = versions_used(tasks + [SimpleNamespace(id="t4", hyperparams={})])
    assert found[url_of()]["c1"].runs == ("t1", "t2")
    assert found[url_of()]["c1"].content_hash == "h1.dir"
    assert found[url_of()]["c2"].runs == ("t3",)
    assert found[url_of()]["c1"].storage == "s3"


def test_datasets_written_under_a_listing_are_readable_as_plain_files(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"c1": {"a.txt": ALPHA}})
    root, _ = export(tmp_path, company, [repo], reader, {url_of(): {"c1": used(hashes["c1"])}})
    target = os.readlink(root / "datasets" / "ds" / "versions" / "c1" / "data" / "a.txt")
    assert target.startswith("../") and target.endswith(f"/.store/md5-{hashlib.md5(ALPHA).hexdigest()}")


def test_newest_commit_takes_the_hash_git_gives_before_the_one_a_run_recorded(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    reader, hashes = build(company, {"old": {"a.txt": ALPHA}, "new": {"a.txt": BETA}})
    versions = {url_of(): {"c2": used(hashes["old"])}}  # a run recorded the hash of an older state of c2
    root, report = export(
        tmp_path, company, [repo], reader, versions, newest={url_of(): "c2"}, git={"c2": hashes["new"]}
    )
    assert [name for _, name in resolved_links(root)] == [f"md5-{hashlib.md5(BETA).hexdigest()}"]
    assert report["skipped"] == []


class OpenCountingReader(FakeObjectReader):
    """Counts how often each object of the bucket is opened."""

    def __init__(self, objects):
        super().__init__(objects)
        self.opened: list[str] = []

    def open(self, bucket, key):
        self.opened.append(key)
        return super().open(bucket, key)


def test_an_object_shared_by_two_versions_is_read_once(tmp_path):
    company = new_id()
    repo = dataset_repo(company)
    plain, hashes = build(company, {"c1": {"a.txt": ALPHA, "b.txt": BETA}, "c2": {"a.txt": ALPHA, "b.txt": DELTA}})
    reader = OpenCountingReader(plain.objects)
    versions = {url_of(): {"c1": used(hashes["c1"]), "c2": used(hashes["c2"])}}
    export(tmp_path, company, [repo], reader, versions)
    data_reads = [key for key in reader.opened if not key.endswith(".dir")]
    assert len(data_reads) == 3 and len(set(data_reads)) == 3
