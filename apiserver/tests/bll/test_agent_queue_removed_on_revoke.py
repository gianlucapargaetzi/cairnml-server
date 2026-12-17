# apiserver/tests/bll/test_agent_queue_removed_on_revoke.py
"""An agent's queue goes with its agent (bll/queue/agent_queue): revoking the device of an agent removes the queue that
was made for it, unless another agent device of the same machine that is not revoked still uses it. The tasks waiting
in it leave it as the other removals from a queue do, and the shares of the queue go with it."""

from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apiserver.apierrors import errors
from apiserver.apimodels.devices import RevokeRequest
from apiserver.apimodels.queues import DeleteRequest
from apiserver.bll.queue.agent_queue import allocate_agent_queue
from apiserver.bll.queue.queue_access import QueueAccessBLL
from apiserver.database.model.audit import AuditEvent
from apiserver.database.model.auth import AuthUser, Role
from apiserver.database.model.device import Device, DeviceKind
from apiserver.database.model.queue import Entry, Queue
from apiserver.database.model.share import Share
from apiserver.database.model.task.task import Execution, Task, TaskStatus
from apiserver.service_repo.auth import Identity
from apiserver.services import devices as devices_svc
from apiserver.services import queues as queues_svc
from apiserver.tests.db import ensure_db

ensure_db()


class FakeCall:
    HEADER_REAL_IP = "X-Real-IP"

    def __init__(self, identity):
        self.identity = identity
        self.result = SimpleNamespace(data=None, data_model=None)
        self.real_ip = "127.0.0.1"

    def get_header(self, header, default=None):
        return default


@pytest.fixture
def company():
    return f"c-{uuid4().hex[:8]}"


@pytest.fixture
def owner(company):
    user = AuthUser(id=f"u-{uuid4().hex[:8]}", name="owner", company=company, created=datetime.utcnow(), role=Role.user)
    user.save()
    return user


def agent_queue_of(company, owner, machine="gpu-box"):
    queue = allocate_agent_queue(company, owner.id, machine, datetime.utcnow())
    if Queue.objects(id=queue.id).first() is None:
        queue.save()
    return queue


def enrol(company, owner, queue, kind=DeviceKind.agent, revoked=False):
    device = Device(
        id=f"dev_{uuid4().hex}",
        user=owner.id,
        company=company,
        kind=kind,
        name="gpu-box",
        public_key="x",
        created=datetime.utcnow(),
        revoked=revoked,
        queue=queue.id if queue is not None else "",
    )
    device.save()
    return device


def revoke(company, owner, device):
    identity = Identity(user=owner.id, company=company, role=Role.user)
    return devices_svc.revoke(FakeCall(identity), company, RevokeRequest(id=device.id))


def queue_exists(queue):
    return Queue.objects(id=queue.id).first() is not None


def share(company, queue, scope, user="", project="", level="read"):
    Share(
        id=uuid4().hex,
        company=company,
        resource_type="queue",
        resource_id=queue.id,
        scope=scope,
        project=project,
        user=user,
        level=level,
        granted_by="someone",
        created=datetime.utcnow(),
    ).save()


def queued_task(company, owner, queue, enqueue_status=None):
    task_id = uuid4().hex
    now = datetime.utcnow()
    Task(
        id=task_id,
        company=company,
        user=owner.id,
        name=task_id,
        type="training",
        created=now,
        status=TaskStatus.queued,
        enqueue_status=enqueue_status,
        execution=Execution(queue=queue.id),
    ).save()
    Queue.objects(id=queue.id).update_one(push__entries=Entry(task=task_id, added=now))
    return task_id


def test_revoking_an_agent_device_removes_its_queue(company, owner):
    queue = agent_queue_of(company, owner)
    device = enrol(company, owner, queue)

    revoke(company, owner, device)

    assert Device.objects(id=device.id).get().revoked
    assert not queue_exists(queue)
    event = AuditEvent.objects(action="queue.removed", detail__device=device.id).first()
    assert event is not None and event.detail["queue"] == queue.id


def test_the_removed_queue_can_no_longer_be_chosen_for_an_enqueue(company, owner):
    queue = agent_queue_of(company, owner)
    device = enrol(company, owner, queue)
    identity = Identity(user=owner.id, company=company, role=Role.user)
    QueueAccessBLL.assert_can_use(identity, company, queue.id)

    revoke(company, owner, device)

    with pytest.raises(errors.bad_request.InvalidQueueId):
        QueueAccessBLL.assert_can_use(identity, company, queue.id)


def test_the_queue_stays_while_another_agent_device_of_the_machine_is_not_revoked(company, owner):
    queue = agent_queue_of(company, owner)
    first = enrol(company, owner, queue)
    second = enrol(company, owner, queue)  # the machine enrolled again without revoking the first device

    revoke(company, owner, first)
    assert queue_exists(queue)

    revoke(company, owner, second)
    assert not queue_exists(queue)


def test_a_revoked_device_of_the_machine_does_not_keep_the_queue(company, owner):
    queue = agent_queue_of(company, owner)
    enrol(company, owner, queue, revoked=True)
    last = enrol(company, owner, queue)

    revoke(company, owner, last)

    assert not queue_exists(queue)


def test_a_task_waiting_in_the_queue_leaves_it_and_is_not_failed(company, owner):
    queue = agent_queue_of(company, owner)
    device = enrol(company, owner, queue)
    plain = queued_task(company, owner, queue)
    from_draft = queued_task(company, owner, queue, enqueue_status=TaskStatus.created)
    from_published = queued_task(company, owner, queue, enqueue_status=TaskStatus.published)

    revoke(company, owner, device)

    expected = {plain: TaskStatus.created, from_draft: TaskStatus.created, from_published: TaskStatus.published}
    for task_id, status in expected.items():
        task = Task.objects(id=task_id).get()
        assert task.status == status
        assert not task.execution.queue
    assert not queue_exists(queue)


def test_a_task_enqueued_while_the_queue_is_removed_keeps_the_queue_and_is_not_lost(company, owner, monkeypatch):
    from apiserver.bll.queue import queue_bll as queue_bll_module

    queue = agent_queue_of(company, owner)
    device = enrol(company, owner, queue)
    queued_task(company, owner, queue)
    late = {}
    original = queue_bll_module.drop_resource_shares

    def drop_and_enqueue(*args, **kwargs):
        original(*args, **kwargs)
        late["id"] = queued_task(company, owner, queue)  # enqueued after the entries were taken out

    monkeypatch.setattr(queue_bll_module, "drop_resource_shares", drop_and_enqueue)

    revoke(company, owner, device)

    assert Device.objects(id=device.id).get().revoked
    assert queue_exists(queue)
    assert [entry.task for entry in Queue.objects(id=queue.id).get().entries] == [late["id"]]
    assert Task.objects(id=late["id"]).get().status == TaskStatus.queued


def test_the_shares_of_the_queue_go_with_it_and_other_queues_keep_theirs(company, owner):
    queue = agent_queue_of(company, owner, "gpu-box")
    other = agent_queue_of(company, owner, "other-box")
    device = enrol(company, owner, queue)
    share(company, queue, "public")
    share(company, queue, "user", user="friend")
    share(company, queue, "projects", project="root-project")
    share(company, other, "public")

    revoke(company, owner, device)

    assert Share.objects(company=company, resource_type="queue", resource_id=queue.id).count() == 0
    assert Share.objects(company=company, resource_type="queue", resource_id=other.id).count() == 1
    assert queue_exists(other)


def test_revoking_a_client_device_changes_no_queue(company, owner):
    queue = agent_queue_of(company, owner)
    enrol(company, owner, queue)
    laptop = enrol(company, owner, None, kind=DeviceKind.client)

    revoke(company, owner, laptop)

    assert Device.objects(id=laptop.id).get().revoked
    assert queue_exists(queue)


def test_revoking_a_revoked_device_again_does_not_fail_and_changes_no_queue(company, owner):
    queue = agent_queue_of(company, owner)
    device = enrol(company, owner, queue, revoked=True)

    revoke(company, owner, device)

    assert queue_exists(queue)


def test_a_failing_cleanup_does_not_undo_the_revocation(company, owner, monkeypatch):
    from apiserver.bll.queue.queue_bll import QueueBLL

    queue = agent_queue_of(company, owner)
    device = enrol(company, owner, queue)

    def boom(*args, **kwargs):
        raise RuntimeError("storage down")

    monkeypatch.setattr(QueueBLL, "remove_queue", boom)

    revoke(company, owner, device)

    assert Device.objects(id=device.id).get().revoked
    assert queue_exists(queue)


def test_the_machine_enrolled_again_gets_the_same_queue_made_anew(company, owner):
    queue = agent_queue_of(company, owner)
    revoke(company, owner, enrol(company, owner, queue))
    assert not queue_exists(queue)

    again = agent_queue_of(company, owner)

    assert again.id == queue.id
    assert queue_exists(again)
    assert not again.entries


def test_queues_delete_still_refuses_and_says_that_revoking_the_agent_removes_the_queue(company, owner):
    queue = agent_queue_of(company, owner)
    identity = Identity(user=owner.id, company=company, role=Role.user)

    with pytest.raises(errors.bad_request.ValidationError) as caught:
        queues_svc.delete(FakeCall(identity), company, DeleteRequest(queue=queue.id))

    assert "removed when its agent is revoked" in str(caught.value)
    assert queue_exists(queue)
