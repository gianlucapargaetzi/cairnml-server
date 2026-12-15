"""The runtime guard that keeps the export from writing to MongoDB, also through the server code it calls (AC-17)."""

import pytest
from mongoengine import Document, StringField
from mongoengine.connection import get_db

from apiserver.database.defs import Database
from apiserver.export.readonly import WriteRefused, refused_writes, skipping_writes
from apiserver.tests.db import ensure_db
from apiserver.tests.export_support import new_id

ensure_db()


def probe_class():
    class Probe(Document):
        meta = {"db_alias": Database.backend, "collection": f"export_probe_{new_id()}"}
        id = StringField(primary_key=True)
        name = StringField()

    return Probe


@pytest.fixture
def probe():
    model = probe_class()
    yield model
    get_db(Database.backend).drop_collection(model._meta["collection"])


def test_a_save_inside_the_guard_is_refused_and_writes_nothing(probe):
    document = probe(id=new_id(), name="x")
    with refused_writes():
        with pytest.raises(WriteRefused):
            document.save()
    assert probe.objects.count() == 0


@pytest.mark.parametrize("call", ["update", "update_one", "delete", "modify"])
def test_queryset_writes_inside_the_guard_are_refused(probe, call):
    probe(id="a", name="x").save()
    with refused_writes():
        queryset = probe.objects(id="a")
        arguments = {"set__name": "changed"} if call != "delete" else {}
        with pytest.raises(WriteRefused):
            getattr(queryset, call)(**arguments)
    assert probe.objects.get(id="a").name == "x"


def test_reads_and_the_end_of_the_guard_are_untouched(probe):
    probe(id="a", name="x").save()
    with refused_writes():
        assert probe.objects.get(id="a").name == "x"
    probe(id="b", name="y").save()  # after the guard, writes work again
    assert probe.objects.count() == 2


def test_skipping_writes_lets_server_code_run_without_writing(probe):
    """The git access of the server saves a cache value and a 'last used' time: inside skipping_writes those calls
    return and change nothing, so the code that reads through them still works."""
    probe(id="a", name="x").save()
    with refused_writes():
        with skipping_writes():
            probe(id="b", name="y").save()
            probe.objects(id="a").update(set__name="changed")
        with pytest.raises(WriteRefused):  # back to refusing
            probe(id="c", name="z").save()
    assert sorted(item.id for item in probe.objects) == ["a"]
    assert probe.objects.get(id="a").name == "x"


def test_skipping_writes_outside_the_guard_changes_nothing_either(probe):
    with skipping_writes():
        probe(id="a", name="x").save()
    assert probe.objects.count() == 0
