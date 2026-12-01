"""Where the export writes its files: a directory or a streamed tar.gz, both with a content store and SHA256SUMS.

Content is written once under ``.store/<key>``; places are relative symbolic links to it. A stored object whose bytes
differ from the announced size or hash is kept as a complete member, marked invalid, and never linked.
"""

import hashlib
import io
import os
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from apiserver.export.errors import ExportIntegrityError

STORE = ".store"
SUMS = "SHA256SUMS"
CHUNK = 1 << 20


@dataclass(frozen=True)
class _Stored:
    """A content object: its sha256 and whether its bytes matched the announced size and hash."""

    sha256: str
    valid: bool


class _Feed:
    """Gives a writer exactly ``size`` bytes: the stream's bytes, zero-padded or cut, hashed as they pass."""

    def __init__(self, stream: BinaryIO, size: int) -> None:
        self._stream = stream
        self._size = size
        self._produced = 0
        self._eof = False
        self._hash = hashlib.sha256()
        self.short = False
        self.long = False

    def read(self, n: int = -1) -> bytes:
        """The next bytes of the member, at most n of them, never past the announced size."""
        remaining = self._size - self._produced
        if remaining <= 0:
            return b""
        want = remaining if n is None or n < 0 else min(n, remaining)
        parts: list[bytes] = []
        got = 0
        while got < want and not self._eof:
            chunk = self._stream.read(want - got)
            if not chunk:
                self._eof = True
                break
            if len(chunk) > want - got:
                self.long = True
                chunk = chunk[: want - got]
            parts.append(chunk)
            got += len(chunk)
        if got < want:
            self.short = True
            parts.append(b"\0" * (want - got))
        data = b"".join(parts)
        self._produced += len(data)
        self._hash.update(data)
        return data

    def finish(self) -> str:
        """Check for bytes after the announced size, and return the sha256 of the member's bytes."""
        if not self._eof and not self.short and self._produced == self._size and self._stream.read(1):
            self.long = True
        return self._hash.hexdigest()


def _safe_path(path: str) -> str:
    """Return path when it is a relative path that stays inside the export; raise ValueError otherwise."""
    if not path or path.startswith("/") or "\0" in path:
        raise ValueError(f"not a path inside the export: {path!r}")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError(f"not a path inside the export: {path!r}")
    return path


def _check_key(store_key: str) -> None:
    """A store key is one path segment: no folder, no empty, '.' or '..' name."""
    if "/" in store_key:
        raise ValueError(f"a store key is one name, not a path: {store_key!r}")
    _safe_path(store_key)


class Sink:
    """Writes the export's members; subclasses decide how a member is written, the rules are the same for all."""

    def __init__(self) -> None:
        self._paths: set[str] = {SUMS}
        self._files: dict[str, str] = {}
        self._objects: dict[str, _Stored] = {}
        self._closed = False

    def put_bytes(self, path: str, data: bytes) -> str:
        """Write a regular file at path and return its sha256."""
        self._check_open()
        self._reserve(path)
        feed = _Feed(io.BytesIO(data), len(data))
        self._write_file(path, len(data), feed)
        digest = feed.finish()
        self._files[path] = digest
        return digest

    def put_object(self, store_key: str, size: int, stream: BinaryIO, expect_sha256: str | None = None) -> str:
        """Store the object once under .store/<store_key> and return its sha256.

        A stream of the wrong length or with another hash is kept as a complete but invalid member and raises
        ExportIntegrityError; a valid key already stored is returned without reading the stream.
        """
        self._check_open()
        _check_key(store_key)
        if size < 0:
            raise ValueError("the announced size is negative")
        known = self._objects.get(store_key)
        if known is not None:
            if not known.valid:
                raise ExportIntegrityError(f"{store_key} is invalid: its bytes differed from the announced ones")
            return known.sha256
        path = f"{STORE}/{store_key}"
        self._reserve(path)
        feed = _Feed(stream, size)
        self._write_file(path, size, feed)
        digest = feed.finish()
        self._files[path] = digest
        problems: list[str] = []
        if feed.short:
            problems.append("the stream ended before the announced size")
        if feed.long:
            problems.append("the stream was longer than the announced size")
        if expect_sha256 is not None and digest != expect_sha256.lower():
            problems.append("the sha256 differs from the announced one")
        self._objects[store_key] = _Stored(sha256=digest, valid=not problems)
        if problems:
            raise ExportIntegrityError(f"{store_key}: {'; '.join(problems)}")
        return digest

    def has_object(self, store_key: str) -> bool:
        """True when the key is stored and its bytes were valid."""
        known = self._objects.get(store_key)
        return known is not None and known.valid

    def link(self, path: str, store_key: str) -> None:
        """Make path a relative symbolic link to the valid stored object store_key."""
        self._check_open()
        _check_key(store_key)
        if not self.has_object(store_key):
            raise ValueError(f"{store_key} is not a valid stored object")
        self._reserve(path)
        depth = len(path.split("/")) - 1
        self._write_link(path, "../" * depth + f"{STORE}/{store_key}")

    def close(self) -> None:
        """Write SHA256SUMS as the last member and finish the output. Closing twice does nothing."""
        if self._closed:
            return
        lines = "".join(f"{digest}  {path}\n" for path, digest in sorted(self._files.items()))
        data = lines.encode("utf-8")
        self._write_file(SUMS, len(data), _Feed(io.BytesIO(data), len(data)))
        self._closed = True
        self._finish()

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("the sink is closed")

    def _reserve(self, path: str) -> None:
        """Check path is a new, safe member path and take it."""
        _safe_path(path)
        if path in self._paths:
            raise ValueError(f"{path} is already written")
        self._paths.add(path)

    def _write_file(self, path: str, size: int, feed: _Feed) -> None:
        """Write the member at path, reading exactly size bytes from feed."""
        raise NotImplementedError

    def _write_link(self, path: str, target: str) -> None:
        """Write a symbolic link member at path that points to target."""
        raise NotImplementedError

    def _finish(self) -> None:
        """Release what the subclass holds open once the last member is written."""


class DirectorySink(Sink):
    """Writes the export as real files and links under root."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self._root = root
        root.mkdir(parents=True, exist_ok=True)

    def _write_file(self, path: str, size: int, feed: _Feed) -> None:
        target = self._root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as out:
            while chunk := feed.read(CHUNK):
                out.write(chunk)
        os.chmod(target, 0o644)

    def _write_link(self, path: str, target: str) -> None:
        full = self._root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, full)


class TarSink(Sink):
    """Streams the export as a gzipped tar into fileobj, every member below the folder top."""

    def __init__(self, fileobj: BinaryIO, top: str, mtime: int | None = None) -> None:
        super().__init__()
        if not top or "/" in top or top in (".", ".."):
            raise ValueError(f"not a folder name: {top!r}")
        self._top = top
        self._mtime = int(time.time()) if mtime is None else mtime
        self._tar = tarfile.open(fileobj=fileobj, mode="w|gz")

    def _write_file(self, path: str, size: int, feed: _Feed) -> None:
        info = tarfile.TarInfo(f"{self._top}/{path}")
        info.size = size
        info.mode = 0o644
        info.mtime = self._mtime
        self._tar.addfile(info, feed)

    def _write_link(self, path: str, target: str) -> None:
        info = tarfile.TarInfo(f"{self._top}/{path}")
        info.type = tarfile.SYMTYPE
        info.linkname = target
        info.mode = 0o777
        info.mtime = self._mtime
        self._tar.addfile(info)

    def _finish(self) -> None:
        self._tar.close()
