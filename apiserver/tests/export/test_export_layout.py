"""LAYOUT patterns of the export (layout.py), plus the shared test support (export_support.py)."""

import hashlib
import io
import json
import tarfile

import pytest

from apiserver.export.layout import LAYOUT, matches
from apiserver.tests.export_support import FakeObjectReader, dvc_version, new_id, read_tar


def test_layout_matches_run_yaml_of_a_run():
    assert matches("projects/a/runs/b/run.yaml")


def test_layout_does_not_match_run_yaml_directly_under_project():
    assert not matches("projects/a/run.yaml")


def test_layout_trailing_double_star_matches_one_or_more_segments():
    assert matches("datasets/x/versions/v/data/a/b/c.txt")
    assert matches("datasets/x/versions/v/data/c.txt")
    assert not matches("datasets/x/versions/v/data")


def test_layout_single_star_does_not_cross_a_slash():
    assert not matches("projects/a/b/runs/c/run.yaml")


def test_layout_top_level_and_store_files():
    assert matches("README.md")
    assert matches("SHA256SUMS")
    assert matches(".store/sha256-abc")
    assert not matches(".store/sha256-abc/extra")


def test_layout_entries_are_pattern_and_meaning_pairs():
    assert LAYOUT
    for pattern, meaning in LAYOUT:
        assert isinstance(pattern, str) and pattern
        assert isinstance(meaning, str) and meaning


def test_fake_object_reader_serves_size_stream_and_exists():
    reader = FakeObjectReader({("dataset", "company/o/n/files/x"): b"alpha\n"})
    assert reader.size("dataset", "company/o/n/files/x") == 6
    assert reader.exists("dataset", "company/o/n/files/x")
    assert not reader.exists("dataset", "missing")
    with reader.open("dataset", "company/o/n/files/x") as stream:
        assert stream.read() == b"alpha\n"


def test_fake_object_reader_missing_object_raises_file_not_found():
    reader = FakeObjectReader({})
    with pytest.raises(FileNotFoundError):
        reader.open("dataset", "missing")


def test_new_id_is_unique_hex():
    first, second = new_id(), new_id()
    assert first != second
    assert len(first) == 32
    int(first, 16)


def test_dvc_version_reproduces_spike_1_fixture():
    files = {"a.txt": b"alpha\n", "b.txt": b"beta\n", "sub/a-copy.txt": b"alpha\n"}
    objects, root_hash = dvc_version(
        "company/owner/name",
        files,
    )
    assert hashlib.md5(b"alpha\n").hexdigest() == "9f9f90dbe3e5ee1218c86b8839db1995"
    assert root_hash == "c1c5f650bc2e2012cb55a95976f37a26.dir"
    assert len(objects) == 3
    assert "company/owner/name/files/md5/9f/9f90dbe3e5ee1218c86b8839db1995" in objects
    assert objects["company/owner/name/files/md5/9f/9f90dbe3e5ee1218c86b8839db1995"] == b"alpha\n"
    listing_key = "company/owner/name/files/md5/c1/c5f650bc2e2012cb55a95976f37a26.dir"
    listing = json.loads(objects[listing_key])
    assert listing == [
        {"md5": "9f9f90dbe3e5ee1218c86b8839db1995", "relpath": "a.txt"},
        {"md5": "f0cf2a92516045024a0c99147b28f05b", "relpath": "b.txt"},
        {"md5": "9f9f90dbe3e5ee1218c86b8839db1995", "relpath": "sub/a-copy.txt"},
    ]
    assert list(listing[0].keys()) == ["md5", "relpath"]


def test_read_tar_returns_type_and_content_per_member():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        data = b"hello"
        info = tarfile.TarInfo("top/a.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("top/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../.store/sha256-abc"
        tar.addfile(link)
    members = read_tar(buffer.getvalue())
    assert members["top/a.txt"] == ("file", b"hello")
    assert members["top/link"] == ("symlink", "../.store/sha256-abc")


def test_layout_star_inside_a_segment_matches_file_extensions():
    run = "projects/p/runs/r__1"
    assert matches(f"{run}/plots/loss/train_1.json")
    assert matches(f"{run}/metrics/loss/train.vector.csv")
    assert matches("projects/p/reports/notes__1.md")
    assert not matches(f"{run}/plots/loss/train_1.txt")
    assert not matches(f"{run}/plots/loss/a/b.json")
