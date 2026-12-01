"""A runtime guard: no write to MongoDB can happen while the export runs, also through the server code it calls.

The static test (test_export_no_writes.py) keeps write calls out of the export's own modules. The server's git access
is not the export's code, and it writes: it saves a cached "is this repository public" answer, and it records the time
a credential was last used. ``refused_writes`` makes every mongoengine write raise ``WriteRefused`` for as long as it is
open, so the export can never change the server's data by accident. ``skipping_writes`` is the one narrow exception: it
turns those writes into calls that do nothing, for the server code that reads through such a cache.
"""

from contextlib import contextmanager
from threading import RLock

from mongoengine import Document
from mongoengine.queryset.base import BaseQuerySet

DOCUMENT_WRITES = ("save", "update", "delete", "modify")
QUERYSET_WRITES = ("update", "update_one", "upsert_one", "delete", "insert", "modify")
_NOTHING = {"update": 0, "update_one": 0, "upsert_one": None, "delete": 0, "insert": [], "modify": None, "save": None}


class WriteRefused(Exception):
    """Something tried to write to MongoDB during the export."""


_lock = RLock()
_modes: list[str] = []
_originals: list[tuple[type, str, object]] = []


def _wrap(name: str):
    def guarded(self, *args, **kwargs):
        mode = _modes[-1] if _modes else "refuse"
        if mode == "skip":
            return _NOTHING.get(name)
        raise WriteRefused(f"the export refuses to write to MongoDB ({name})")

    guarded.__name__ = name
    return guarded


def _install() -> None:
    for owner, names in ((Document, DOCUMENT_WRITES), (BaseQuerySet, QUERYSET_WRITES)):
        for name in names:
            _originals.append((owner, name, owner.__dict__[name]))
            setattr(owner, name, _wrap(name))


def _uninstall() -> None:
    while _originals:
        owner, name, original = _originals.pop()
        setattr(owner, name, original)


@contextmanager
def _guard(mode: str):
    with _lock:
        if not _modes:
            _install()
        _modes.append(mode)
    try:
        yield
    finally:
        with _lock:
            _modes.pop()
            if not _modes:
                _uninstall()


def refused_writes():
    """While open, every mongoengine write raises WriteRefused."""
    return _guard("refuse")


def skipping_writes():
    """While open, every mongoengine write does nothing and returns an empty result (for server code that caches)."""
    return _guard("skip")
