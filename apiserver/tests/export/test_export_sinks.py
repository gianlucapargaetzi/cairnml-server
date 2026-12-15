"""Directory and streaming tar sinks: content store, links, SHA256SUMS and integrity handling (sinks.py)."""

import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path
from typing import BinaryIO

import pytest

from apiserver.export.errors import ExportIntegrityError
from apiserver.export.sinks import DirectorySink, Sink, TarSink
from apiserver.tests.export_support import read_tar

TOP = "export"
MTIME = 1700000000
KINDS = ["dir", "tar"]


class Out:
    """One sink of either kind, with the way to read back what it wrote."""

    def __init__(self, kind: str, base: Path) -> None:
        base.mkdir(parents=True, exist_ok=True)
        self.kind = kind
        self.archive = base / "export.tar.gz"
        self.root = base / "export"
        self.fileobj: BinaryIO | None = None
        if kind == "dir":
            self.sink: Sink = DirectorySink(self.root)
        else:
            self.fileobj = open(self.archive, "wb")
            self.sink = TarSink(self.fileobj, top=TOP, mtime=MTIME)

    def close(self) -> dict[str, tuple[str, bytes | str]]:
        """Close the sink and return the tree it wrote as {path: (type, content)} without the top folder."""
        self.sink.close()
        if self.fileobj is None:
            return read_tree(self.root)
        self.fileobj.close()
        members = read_tar(self.archive)
        assert all(name.startswith(f"{TOP}/") for name in members), sorted(members)
        return {name[len(TOP) + 1 :]: value for name, value in members.items()}


def read_tree(root: Path) -> dict[str, tuple[str, bytes | str]]:
    """The tree under root as {path: (type, content)}, the same shape read_tar gives."""
    tree: dict[str, tuple[str, bytes | str]] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                tree[rel] = ("symlink", os.readlink(full))
            else:
                tree[rel] = ("file", full.read_bytes())
    return tree


def extract(archive: Path, dest: Path) -> Path:
    """Extract the archive with the tar command into dest and return the top folder."""
    dest.mkdir()
    subprocess.run(["tar", "-xzf", str(archive), "-C", str(dest)], check=True)
    return dest / TOP


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_sums(root: Path) -> set[str]:
    """Check every line of SHA256SUMS against the file it names; return the listed paths."""
    listed: set[str] = set()
    lines = (root / "SHA256SUMS").read_text().splitlines()
    for line in lines:
        digest, path = line.split("  ", 1)
        assert sha((root / path).read_bytes()) == digest, path
        listed.add(path)
    regular = set()
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            full = Path(dirpath) / name
            if not full.is_symlink():
                regular.add(full.relative_to(root).as_posix())
    assert listed == regular - {"SHA256SUMS"}
    assert lines == sorted(lines, key=lambda line: line.split("  ", 1)[1])
    return listed


class Exploding(io.RawIOBase):
    """A stream that fails the test when anything reads it."""

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        raise AssertionError("the stream must not be read")


@pytest.mark.parametrize("kind", KINDS)
def test_tar_has_one_top_folder_and_sha256sums_last(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    out.sink.put_bytes("README.md", b"hello")
    out.sink.put_object("sha256-aa", 3, io.BytesIO(b"abc"))
    out.sink.link("projects/p/a.bin", "sha256-aa")
    tree = out.close()
    assert tree["README.md"] == ("file", b"hello")
    assert tree[".store/sha256-aa"] == ("file", b"abc")
    assert tree["projects/p/a.bin"] == ("symlink", "../../.store/sha256-aa")
    if kind == "tar":
        with tarfile.open(out.archive) as archive:
            names = archive.getnames()
        assert all(name.startswith(f"{TOP}/") for name in names)
        assert names[-1] == f"{TOP}/SHA256SUMS"
        assert names.count(f"{TOP}/SHA256SUMS") == 1


@pytest.mark.parametrize("kind", KINDS)
def test_same_object_put_twice_is_stored_once_and_both_links_resolve(kind: str, tmp_path: Path) -> None:
    data = b"the same bytes"
    out = Out(kind, tmp_path)
    key = "sha256-" + sha(data)
    assert out.sink.put_object(key, len(data), io.BytesIO(data)) == sha(data)
    assert out.sink.put_object(key, len(data), io.BytesIO(data)) == sha(data)
    assert out.sink.has_object(key)
    out.sink.link("projects/p/runs/r/artifacts/a/f.bin", key)
    out.sink.link("projects/q/model.bin", key)
    tree = out.close()
    store_members = [path for path in tree if path.startswith(".store/")]
    assert store_members == [f".store/{key}"]
    if kind == "dir":
        assert (tmp_path / "export" / "projects/p/runs/r/artifacts/a/f.bin").read_bytes() == data
    link_target = f"../../../../../../.store/{key}"
    assert tree["projects/p/runs/r/artifacts/a/f.bin"] == ("symlink", link_target)
    assert tree["projects/q/model.bin"] == ("symlink", f"../../.store/{key}")
    if kind == "tar":
        root = extract(out.archive, tmp_path / "extracted")
        assert (root / "projects/p/runs/r/artifacts/a/f.bin").read_bytes() == data
        assert (root / "projects/q/model.bin").read_bytes() == data
        assert os.readlink(root / "projects/p/runs/r/artifacts/a/f.bin") == link_target
        verify_sums(root)


def test_tar_members_have_fixed_modes_and_mtime(tmp_path: Path) -> None:
    out = Out("tar", tmp_path)
    out.sink.put_bytes("README.md", b"x")
    out.sink.put_object("sha256-bb", 1, io.BytesIO(b"y"))
    out.sink.link("projects/p/y.bin", "sha256-bb")
    out.close()
    with tarfile.open(out.archive) as archive:
        members = {member.name: member for member in archive.getmembers()}
    assert members[f"{TOP}/README.md"].mode == 0o644
    assert members[f"{TOP}/.store/sha256-bb"].mode == 0o644
    assert members[f"{TOP}/projects/p/y.bin"].issym()
    assert members[f"{TOP}/projects/p/y.bin"].mode == 0o777
    assert all(member.mtime == MTIME for member in members.values())
    assert not any(member.isdir() for member in members.values())


@pytest.mark.parametrize("kind", KINDS)
def test_short_stream_is_padded_raises_and_its_key_cannot_be_linked(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    with pytest.raises(ExportIntegrityError):
        out.sink.put_object("sha256-cc", 10, io.BytesIO(b"abc"))
    assert not out.sink.has_object("sha256-cc")
    with pytest.raises(ValueError):
        out.sink.link("projects/p/c.bin", "sha256-cc")
    tree = out.close()
    assert tree[".store/sha256-cc"] == ("file", b"abc" + b"\0" * 7)
    assert "projects/p/c.bin" not in tree


@pytest.mark.parametrize("kind", KINDS)
def test_overlong_stream_is_cut_at_the_announced_size(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    with pytest.raises(ExportIntegrityError):
        out.sink.put_object("sha256-dd", 3, io.BytesIO(b"abcdef"))
    tree = out.close()
    assert tree[".store/sha256-dd"] == ("file", b"abc")


@pytest.mark.parametrize("kind", KINDS)
def test_expect_sha256_mismatch_behaves_like_a_short_stream(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    with pytest.raises(ExportIntegrityError):
        out.sink.put_object("sha256-ee", 3, io.BytesIO(b"abc"), expect_sha256="00" * 32)
    assert not out.sink.has_object("sha256-ee")
    tree = out.close()
    assert tree[".store/sha256-ee"] == ("file", b"abc")


@pytest.mark.parametrize("kind", KINDS)
def test_expect_sha256_match_is_valid(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    assert out.sink.put_object("sha256-ff", 3, io.BytesIO(b"abc"), expect_sha256=sha(b"abc")) == sha(b"abc")
    assert out.sink.has_object("sha256-ff")
    out.close()


@pytest.mark.parametrize("kind", KINDS)
def test_stray_member_of_an_invalid_key_is_listed_in_sha256sums(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    out.sink.put_bytes("README.md", b"x")
    with pytest.raises(ExportIntegrityError):
        out.sink.put_object("sha256-cc", 10, io.BytesIO(b"abc"))
    out.close()
    root = out.root if kind == "dir" else extract(out.archive, tmp_path / "extracted")
    listed = verify_sums(root)
    assert ".store/sha256-cc" in listed
    assert "README.md" in listed
    assert "SHA256SUMS" not in listed


@pytest.mark.parametrize("kind", KINDS)
def test_sha256sums_matches_the_extracted_tree(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    out.sink.put_bytes("README.md", b"readme")
    out.sink.put_object("sha256-aa", 3, io.BytesIO(b"abc"))
    out.sink.link("projects/p/a.bin", "sha256-aa")
    out.sink.put_bytes("projects/p/project.yaml", b"name: p\n")
    out.close()
    root = out.root if kind == "dir" else extract(out.archive, tmp_path / "extracted")
    verify_sums(root)


@pytest.mark.parametrize("kind", KINDS)
def test_put_bytes_twice_to_one_path_raises(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    assert out.sink.put_bytes("a/b.txt", b"one") == sha(b"one")
    with pytest.raises(ValueError):
        out.sink.put_bytes("a/b.txt", b"two")
    tree = out.close()
    assert tree["a/b.txt"] == ("file", b"one")


@pytest.mark.parametrize("kind", KINDS)
def test_directory_and_tar_sinks_give_the_same_tree(kind: str, tmp_path: Path) -> None:
    def run(out: Out) -> dict[str, tuple[str, bytes | str]]:
        out.sink.put_bytes("README.md", b"readme")
        out.sink.put_object("sha256-aa", 4, io.BytesIO(b"abcd"))
        out.sink.put_object("sha256-aa", 4, Exploding())
        out.sink.link("projects/p/runs/r/artifacts/a/f.bin", "sha256-aa")
        out.sink.put_bytes("projects/p/project.yaml", b"name: p\n")
        with pytest.raises(ExportIntegrityError):
            out.sink.put_object("md5-bb", 5, io.BytesIO(b"ab"))
        out.sink.put_object("md5-cc", 3, io.BytesIO(b"xyz"))
        out.sink.link("datasets/d/versions/v/data/x.csv", "md5-cc")
        return out.close()

    expected = run(Out("dir", tmp_path / "dir_reference"))
    assert run(Out(kind, tmp_path / "other")) == expected
    assert expected[".store/md5-bb"] == ("file", b"ab\0\0\0")
    assert expected["datasets/d/versions/v/data/x.csv"] == ("symlink", "../../../../../.store/md5-cc")


@pytest.mark.parametrize("kind", KINDS)
def test_second_put_object_of_a_valid_key_does_not_read_the_stream(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    out.sink.put_object("sha256-aa", 3, io.BytesIO(b"abc"))
    assert out.sink.put_object("sha256-aa", 3, Exploding()) == sha(b"abc")
    out.close()


@pytest.mark.parametrize("kind", KINDS)
def test_later_put_object_of_an_invalid_key_raises_without_reading(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    with pytest.raises(ExportIntegrityError):
        out.sink.put_object("sha256-cc", 10, io.BytesIO(b"abc"))
    with pytest.raises(ExportIntegrityError):
        out.sink.put_object("sha256-cc", 10, Exploding())
    out.close()


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "path",
    ["", "/etc/passwd", "../escape", "a/../../b", "a/..", "..", "a//b", "./x", "a/."],
)
def test_invalid_paths_raise_for_every_write(kind: str, path: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    with pytest.raises(ValueError):
        out.sink.put_bytes(path, b"x")
    with pytest.raises(ValueError):
        out.sink.link(path, "sha256-aa")
    with pytest.raises(ValueError):
        out.sink.put_object(path, 1, io.BytesIO(b"x"))
    tree = out.close()
    assert set(tree) == {"SHA256SUMS"}


@pytest.mark.parametrize("kind", KINDS)
def test_link_to_an_unknown_key_raises(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    with pytest.raises(ValueError):
        out.sink.link("projects/p/a.bin", "sha256-missing")
    out.close()


@pytest.mark.parametrize("kind", KINDS)
def test_put_after_close_raises(kind: str, tmp_path: Path) -> None:
    out = Out(kind, tmp_path)
    out.close()
    with pytest.raises(RuntimeError):
        out.sink.put_bytes("late.txt", b"x")


@pytest.mark.parametrize("kind", KINDS)
def test_five_mib_object_round_trips(kind: str, tmp_path: Path) -> None:
    data = bytes(range(256)) * (5 * 1024 * 4)
    assert len(data) == 5 * 1024 * 1024
    out = Out(kind, tmp_path)
    key = "sha256-" + sha(data)
    out.sink.put_object(key, len(data), io.BytesIO(data))
    out.sink.link("projects/p/big.bin", key)
    out.close()
    root = out.root if kind == "dir" else extract(out.archive, tmp_path / "extracted")
    assert (root / "projects/p/big.bin").read_bytes() == data
    assert (root / ".store" / key).read_bytes() == data
    verify_sums(root)
