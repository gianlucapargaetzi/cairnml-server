"""The two exception classes of the export (errors.py)."""

import pytest

from apiserver.export.errors import DatastoreUnreachable, ExportIntegrityError


def test_integrity_error_is_an_exception_and_carries_its_message():
    with pytest.raises(ExportIntegrityError, match="size differs"):
        raise ExportIntegrityError("size differs")


def test_datastore_unreachable_is_an_exception_and_carries_its_message():
    with pytest.raises(DatastoreUnreachable, match="mongodb"):
        raise DatastoreUnreachable("mongodb")


def test_the_two_classes_are_distinct():
    assert not issubclass(ExportIntegrityError, DatastoreUnreachable)
    assert not issubclass(DatastoreUnreachable, ExportIntegrityError)
