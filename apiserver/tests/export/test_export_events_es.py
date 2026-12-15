"""The Elasticsearch iterator of the export: arguments, paging order and error mapping (events_es.py)."""

from typing import Any

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import ApiError
from elasticsearch import ConnectionError as EsConnectionError
from elasticsearch import ConnectionTimeout

from apiserver.bll.event.event_common import EventType
from apiserver.export import events_es
from apiserver.export.errors import DatastoreUnreachable
from apiserver.export.events_es import iter_task_events


def _api_error(status: int) -> ApiError:
    meta = ApiResponseMeta(
        status=status,
        http_version="1.1",
        headers=HttpHeaders(),
        duration=0.0,
        node=NodeConfig("http", "localhost", 9200),
    )
    return ApiError(message=f"status {status}", body={}, meta=meta)


class _ScanRecorder:
    """Stands in for elasticsearch.helpers.scan: records the call and yields hits or raises."""

    def __init__(self, hits: list[dict] | None = None, error: Exception | None = None) -> None:
        self.hits = hits or []
        self.error = error
        self.args: tuple = ()
        self.kwargs: dict[str, Any] = {}

    def __call__(self, *args: Any, **kwargs: Any):
        self.args = args
        self.kwargs = kwargs
        if self.error is not None:
            raise self.error
        yield from self.hits


@pytest.fixture
def scan(monkeypatch: pytest.MonkeyPatch) -> _ScanRecorder:
    recorder = _ScanRecorder(
        hits=[{"_source": {"metric": "loss", "iter": 1}}, {"_source": {"metric": "loss", "iter": 2}}]
    )
    monkeypatch.setattr(events_es.helpers, "scan", recorder)
    return recorder


def test_iter_task_events_yields_sources_with_index_term_query_and_paging(scan: _ScanRecorder):
    client = object()

    events = list(iter_task_events(client, "COMP1", EventType.metrics_scalar, "task123", batch=500))

    assert events == [{"metric": "loss", "iter": 1}, {"metric": "loss", "iter": 2}]
    assert scan.args == (client,)
    assert scan.kwargs["index"] == "events-training_stats_scalar-comp1"
    assert scan.kwargs["query"] == {"query": {"term": {"task": "task123"}}}
    assert scan.kwargs["size"] == 500
    assert scan.kwargs["preserve_order"] is True


def test_iter_task_events_default_batch_is_1000(scan: _ScanRecorder):
    list(iter_task_events(object(), "COMP1", EventType.task_log, "task123"))

    assert scan.kwargs["size"] == 1000
    assert scan.kwargs["index"] == "events-log-comp1"


@pytest.mark.parametrize(
    "error",
    [
        EsConnectionError("connection refused"),
        ConnectionTimeout("timed out"),
        _api_error(503),
        _api_error(401),
    ],
    ids=["connection_error", "connection_timeout", "api_503", "api_401"],
)
def test_unreachable_datastore_becomes_datastore_unreachable(monkeypatch: pytest.MonkeyPatch, error: Exception):
    monkeypatch.setattr(events_es.helpers, "scan", _ScanRecorder(error=error))

    with pytest.raises(DatastoreUnreachable) as info:
        list(iter_task_events(object(), "COMP1", EventType.metrics_plot, "task123"))

    assert info.value.__cause__ is error


@pytest.mark.parametrize("status", [400, 500])
def test_other_api_errors_are_raised_unchanged(monkeypatch: pytest.MonkeyPatch, status: int):
    error = _api_error(status)
    monkeypatch.setattr(events_es.helpers, "scan", _ScanRecorder(error=error))

    with pytest.raises(ApiError) as info:
        list(iter_task_events(object(), "COMP1", EventType.metrics_plot, "task123"))

    assert info.value is error


def test_an_event_index_that_does_not_exist_means_no_events(monkeypatch: pytest.MonkeyPatch):
    """A company that never reported a debug image has no such index: that is an empty run, not a failure."""
    monkeypatch.setattr(events_es.helpers, "scan", _ScanRecorder(error=_api_error(404)))
    assert list(iter_task_events(object(), "COMP1", EventType.metrics_image, "task123")) == []
