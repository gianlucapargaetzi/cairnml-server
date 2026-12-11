"""Reads the events of one task from Elasticsearch for the export, page by page."""

from typing import Iterator

from elasticsearch import ApiError, Elasticsearch, helpers
from elasticsearch import ConnectionError as EsConnectionError
from elasticsearch import ConnectionTimeout

from apiserver.bll.event.event_common import EventType, get_index_name
from apiserver.export.errors import DatastoreUnreachable

# HTTP statuses that mean the store is down, overloaded or refuses the export's own credentials.
UNREACHABLE_STATUSES = frozenset({401, 403, 429, 502, 503, 504})


def iter_task_events(
    es: Elasticsearch,
    company: str,
    event_type: EventType,
    task_id: str,
    batch: int = 1000,
) -> Iterator[dict]:
    """The stored events of one task and type, in stored order; a store that cannot be reached is fatal."""
    index = get_index_name(company, event_type.value)
    query = {"query": {"term": {"task": task_id}}}
    try:
        for hit in helpers.scan(es, index=index, query=query, size=batch, preserve_order=True):
            yield hit["_source"]
    except (EsConnectionError, ConnectionTimeout) as ex:
        raise DatastoreUnreachable(f"Elasticsearch cannot be reached: {ex}") from ex
    except ApiError as ex:
        if ex.status_code == 404:  # no such index: the company never reported this kind of event, so the run has none
            return
        if ex.status_code in UNREACHABLE_STATUSES:
            raise DatastoreUnreachable(f"Elasticsearch refused the export (status {ex.status_code}): {ex}") from ex
        raise
