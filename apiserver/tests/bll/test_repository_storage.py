"""The keys for a dataset's bucket prefix: which repository a request names, which prefixes the keys reach, and who may ask
(apiserver/bll/repository_storage)."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apiserver.apierrors import errors
from apiserver.bll import repositories as repos
from apiserver.bll import repository_storage as storage
from apiserver.database.model.audit import AuditEvent
from apiserver.database.model.auth import AuthUser
from apiserver.database.model.project import Project, ProjectMember, ProjectRole
from apiserver.database.model.repository import Assignment, RegistryEntry, Repository, RepositoryCheck
from apiserver.database.model.share import Share
from apiserver.idp import public_origin
from apiserver.tests.db import ensure_db

ensure_db()

GITHUB = "https://github.com/acme/cars"
ENTERPRISE = "https://github.zhaw.ch/acme/cars"


class FakeSts:
    def __init__(self):
        self.calls = []

    def assume_role(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "Credentials": {
                "AccessKeyId": "ak",
                "SecretAccessKey": "sk",
                "SessionToken": "st",
                "Expiration": datetime.utcnow() + timedelta(hours=1),
            }
        }

    def resources(self):
        """The object prefixes (below the bucket) the last policy lets the keys read."""
        policy = json.loads(self.calls[-1]["Policy"])
        return [r.removeprefix("arn:aws:s3:::dataset/").removesuffix("/*") for r in policy["Statement"][0]["Resource"]]

    def actions(self):
        return json.loads(self.calls[-1]["Policy"])["Statement"][0]["Action"]


@pytest.fixture
def world(monkeypatch):
    """A company with an admin, alice (owner of project P), bob (owner of project Q), carol (a reader of P), and an outsider."""
    company = f"c-sto-{uuid4().hex[:8]}"
    now = datetime.utcnow()
    for user, role in (("admin", "admin"), ("alice", "user"), ("bob", "user"), ("carol", "user"), ("dave", "user")):
        AuthUser(id=user, name=user.title(), company=company, role=role, created=now).save()
    p, q = f"p-{company}", f"q-{company}"
    Project(
        id=p,
        company=company,
        user="alice",
        name="P",
        basename="P",
        created=now,
        last_update=now,
        members=[ProjectMember(user="carol", role=ProjectRole.read, added=now, added_by="alice")],
    ).save()
    Project(id=q, company=company, user="bob", name="Q", basename="Q", created=now, last_update=now).save()
    sts = FakeSts()
    monkeypatch.setattr(storage, "_sts", lambda: sts)
    monkeypatch.setattr(public_origin, "storage_endpoint", lambda: "http://store.example")
    world = SimpleNamespace(company=company, p=p, q=q, sts=sts)
    yield world
    for model in (Repository, RegistryEntry, Assignment, RepositoryCheck, Share, Project, AuthUser, AuditEvent):
        model.objects(company=company).delete()


def record(world, address, user="alice", project=None):
    project = project or (world.p if user == "alice" else world.q)
    return repos.record_use(world.company, address, "dataset", user, project)


def keys(world, user, level, repository=None, address=None):
    return storage.dataset_credentials(
        world.company, user, repository, level, is_admin=user == "admin", address=address
    )


def test_a_github_dataset_gets_the_prefix_with_its_host_and_the_old_prefix_covers_the_existing_datasets(world):
    record(world, GITHUB)
    for level in ("read", "read_write"):
        answer = keys(world, "alice", level, address=GITHUB)
        assert answer["prefix"] == f"dataset/{world.company}/@github.com/acme/cars"
        assert world.sts.resources() == [
            f"{world.company}/@github.com/acme/cars",
            f"{world.company}/acme/cars",
        ]
    assert "s3:PutObject" in world.sts.actions()


def test_an_old_client_that_names_only_owner_and_name_still_gets_keys_for_the_github_dataset(world):
    record(world, GITHUB)
    answer = keys(world, "alice", "read_write", repository="acme/cars")
    assert answer["prefix"] == f"dataset/{world.company}/@github.com/acme/cars"
    assert f"{world.company}/acme/cars" in world.sts.resources()


def test_every_spelling_of_the_address_gives_the_same_keys(world):
    record(world, GITHUB)
    seen = set()
    for address in (
        GITHUB,
        GITHUB + ".git",
        "git@github.com:acme/cars.git",
        "ssh://git@github.com/acme/cars",
        "github.com/acme/cars",
    ):
        seen.add(keys(world, "alice", "read", address=address)["prefix"])
    assert len(seen) == 1


def test_the_address_wins_when_it_disagrees_with_the_repository(world):
    record(world, GITHUB)
    answer = keys(world, "alice", "read", repository="other/thing", address=GITHUB)
    assert answer["prefix"].endswith("@github.com/acme/cars")


def test_a_request_that_names_no_repository_is_refused(world):
    with pytest.raises(errors.bad_request.ValidationError):
        keys(world, "alice", "read")


def test_an_enterprise_dataset_gets_keys_for_its_own_record_with_its_own_prefix_only(world):
    record(world, ENTERPRISE)
    answer = keys(world, "alice", "read_write", address=ENTERPRISE)
    assert answer["prefix"] == f"dataset/{world.company}/@github.zhaw.ch/acme/cars"
    assert world.sts.resources() == [
        f"{world.company}/@github.zhaw.ch/acme/cars"
    ]  # the old prefix is github.com's only


def test_the_same_owner_and_name_on_two_hosts_are_two_datasets_with_two_owners(world):
    record(world, ENTERPRISE, user="alice")
    record(world, GITHUB, user="bob")
    keys(world, "alice", "read_write", address=ENTERPRISE)
    # bob sees and owns the github.com one, not alice's enterprise one
    assert keys(world, "bob", "read_write", address=GITHUB)["prefix"].endswith("@github.com/acme/cars")
    with pytest.raises(errors.bad_request.ValidationError, match="no such dataset"):
        keys(world, "bob", "read_write", address=ENTERPRISE)
    # and alice's rights on her enterprise record do not apply to bob's github.com record
    with pytest.raises(errors.bad_request.ValidationError, match="no such dataset"):
        keys(world, "alice", "read_write", address=GITHUB)
    with pytest.raises(errors.bad_request.ValidationError, match="no such dataset"):
        keys(world, "alice", "read_write", repository="acme/cars")


def test_an_address_with_no_record_is_read_by_nobody_and_written_under_the_new_prefix(world):
    with pytest.raises(errors.bad_request.ValidationError, match="no such dataset"):
        keys(world, "alice", "read", address=ENTERPRISE)
    answer = keys(world, "alice", "read_write", address=ENTERPRISE)
    assert answer["prefix"] == f"dataset/{world.company}/@github.zhaw.ch/acme/cars"
    assert world.sts.resources() == [f"{world.company}/@github.zhaw.ch/acme/cars"]
    keys(world, "alice", "read_write", address=GITHUB)
    assert world.sts.resources() == [f"{world.company}/@github.com/acme/cars", f"{world.company}/acme/cars"]


def test_the_level_rules_are_unchanged_for_a_reader_a_stranger_the_admin_and_a_missing_dataset(world):
    record(world, ENTERPRISE)
    assert keys(world, "carol", "read", address=ENTERPRISE)["prefix"].endswith("@github.zhaw.ch/acme/cars")
    with pytest.raises(errors.forbidden.NoWritePermission):
        keys(world, "carol", "read_write", address=ENTERPRISE)
    assert keys(world, "admin", "read_write", address=ENTERPRISE)["bucket"] == "dataset"
    with pytest.raises(errors.bad_request.ValidationError) as hidden:
        keys(world, "dave", "read", address=ENTERPRISE)
    with pytest.raises(errors.bad_request.ValidationError) as missing:
        keys(world, "dave", "read", address="https://github.zhaw.ch/acme/nothing")
    assert hidden.value.msg == missing.value.msg


@pytest.mark.parametrize(
    "address",
    [
        "https://github.zhaw.ch/acme/..",
        "https://github.zhaw.ch/ac*me/cars",
        "https://github.zhaw.ch/acme/ca[r]s",
        "https://github.zhaw.ch/acme",
        "https://github.zhaw.ch/acme/cars/extra",
        "not an address",
    ],
)
def test_an_address_that_is_not_a_plain_owner_and_name_gets_no_keys(world, address):
    with pytest.raises(errors.bad_request.ValidationError):
        keys(world, "alice", "read_write", address=address)
    assert world.sts.calls == []


@pytest.mark.parametrize("repository", ["a@b/c", "acme/..", "acme/ca*rs", "acme", "../x", "a/b/c"])
def test_an_owner_and_name_with_unsafe_characters_gets_no_keys(world, repository):
    with pytest.raises(errors.bad_request.ValidationError):
        keys(world, "alice", "read_write", repository=repository)
    assert world.sts.calls == []
