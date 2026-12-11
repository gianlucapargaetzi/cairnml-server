"""Shared helpers for the export tests: a fake object store, DVC version builders, unique ids and tar readers."""

import hashlib
import io
import json
import tarfile
import uuid
from pathlib import Path
from typing import BinaryIO


class FakeObjectReader:
    """An object store held in a dict of (bucket, key) to bytes; implements the ObjectReader protocol."""

    def __init__(self, objects: dict[tuple[str, str], bytes]) -> None:
        self.objects = objects

    def _get(self, bucket: str, key: str) -> bytes:
        try:
            return self.objects[(bucket, key)]
        except KeyError:
            raise FileNotFoundError(f"{bucket}/{key}") from None

    def size(self, bucket: str, key: str) -> int:
        """The length of the object in bytes."""
        return len(self._get(bucket, key))

    def open(self, bucket: str, key: str) -> BinaryIO:
        """A binary stream of the object's bytes."""
        return io.BytesIO(self._get(bucket, key))

    def exists(self, bucket: str, key: str) -> bool:
        """True when the object is there."""
        return (bucket, key) in self.objects


def new_id() -> str:
    """A unique id as 32 lower-case hex characters, like the ids the server generates."""
    return uuid.uuid4().hex


def dvc_version(prefix_key: str, files: dict[str, bytes]) -> tuple[dict[str, bytes], str]:
    """The objects of one DVC version of a directory, as DVC writes them to the remote.

    Returns ({object key: bytes}, "<md5 of the listing>.dir"). Each file is stored once under
    ``<prefix_key>/files/md5/<md5[:2]>/<md5[2:]>``, and the listing (JSON, entries in the order given) under the same
    scheme with the ``.dir`` suffix.
    """
    objects: dict[str, bytes] = {}
    listing: list[dict[str, str]] = []
    for relpath, data in files.items():
        digest = hashlib.md5(data).hexdigest()
        objects[f"{prefix_key}/files/md5/{digest[:2]}/{digest[2:]}"] = data
        listing.append({"md5": digest, "relpath": relpath})
    listing_bytes = json.dumps(listing).encode("utf-8")
    listing_digest = hashlib.md5(listing_bytes).hexdigest()
    objects[f"{prefix_key}/files/md5/{listing_digest[:2]}/{listing_digest[2:]}.dir"] = listing_bytes
    return objects, f"{listing_digest}.dir"


def read_tar(source: str | Path | bytes) -> dict[str, tuple[str, bytes | str]]:
    """Every member of a tar archive as {path: (type, content)}; a file gives its bytes, a symlink its link name."""
    if isinstance(source, bytes):
        archive = tarfile.open(fileobj=io.BytesIO(source), mode="r:*")
    else:
        archive = tarfile.open(source, mode="r:*")
    members: dict[str, tuple[str, bytes | str]] = {}
    with archive:
        for member in archive.getmembers():
            if member.isfile():
                extracted = archive.extractfile(member)
                members[member.name] = ("file", extracted.read() if extracted else b"")
            elif member.issym():
                members[member.name] = ("symlink", member.linkname)
            elif member.isdir():
                members[member.name] = ("dir", b"")
            else:
                members[member.name] = ("other", b"")
    return members
