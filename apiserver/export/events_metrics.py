"""Scalar and vector metric series as CSV, and the console log of a run.

Events are the ``_source`` dicts of the Elasticsearch event documents. Series are grouped in memory per run.
"""

import csv
import hashlib
import io
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from apiserver.export.names import safe_name, unique_name
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink

SCALAR_HEADER = ["iteration", "value", "timestamp"]
VECTOR_HEADER = ["iteration", "index", "value", "timestamp"]
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

Key = tuple[str, str]


def scalar_rows(events: Iterable[dict]) -> dict[Key, list[tuple]]:
    """The rows (iteration, value, timestamp) of each scalar series by (metric, variant), in order."""
    rows: dict[Key, list[tuple]] = {}
    for event in events:
        key = (str(event.get("metric", "")), str(event.get("variant", "")))
        rows.setdefault(key, []).append((event.get("iter"), event.get("value"), event.get("timestamp")))
    for series in rows.values():
        series.sort(key=lambda row: (row[0] or 0, row[2] or 0))
    return rows


def vector_rows(events: Iterable[dict]) -> dict[Key, list[tuple]]:
    """The rows (iteration, index, value, timestamp) of each vector series by (metric, variant), in order."""
    rows: dict[Key, list[tuple]] = {}
    for event in events:
        key = (str(event.get("metric", "")), str(event.get("variant", "")))
        values = event.get("value", event.get("values"))
        if not isinstance(values, list):
            values = [values]
        series = rows.setdefault(key, [])
        for index, value in enumerate(values):
            series.append((event.get("iter"), index, value, event.get("timestamp")))
    for series in rows.values():
        series.sort(key=lambda row: (row[0] or 0, row[3] or 0))
    return rows


def log_lines(events: Iterable[dict]) -> list[str]:
    """One line per log event, ``<ISO UTC time> <LEVEL> <message>``, in timestamp order."""
    ordered = sorted(events, key=lambda event: event.get("timestamp") or 0)
    return [_log_line(event) for event in ordered]


def write_metrics(
    sink: Sink, run_path: str, events_scalar: Iterable[dict], events_vector: Iterable[dict], report: ExportReport
) -> None:
    """Write metrics/<metric>/<variant>.csv for scalars and <variant>.vector.csv for vectors, under run_path."""
    scalars = scalar_rows(events_scalar)
    vectors = vector_rows(events_vector)
    keys = sorted(set(scalars) | set(vectors))
    folders: dict[str, str] = {}
    folder_taken: set[str] = set()
    files_taken: dict[str, set[str]] = {}
    for metric in sorted({metric for metric, _ in keys}):
        folders[metric] = unique_name(safe_name(metric), _ident(metric), folder_taken)
    series = 0
    for metric, variant in keys:
        folder = folders[metric]
        suffixes = [(".csv", SCALAR_HEADER, scalars)] if (metric, variant) in scalars else []
        if (metric, variant) in vectors:
            suffixes.append((".vector.csv", VECTOR_HEADER, vectors))
        taken = files_taken.setdefault(metric, set())
        stem = _claim_stem(variant, taken, [suffix for suffix, _, _ in suffixes])
        for suffix, header, rows in suffixes:
            path = f"{run_path}/metrics/{folder}/{stem}{suffix}"
            sink.put_bytes(path, _csv_bytes(header, rows[(metric, variant)]))
            series += 1
    report.count("metric_series", series)


def write_log(sink: Sink, run_path: str, events_log: Iterable[dict], report: ExportReport | None = None) -> None:
    """Write console.log under run_path when there is at least one log line."""
    lines = log_lines(events_log)
    if not lines:
        return
    data = "".join(f"{line}\n" for line in lines).encode("utf-8")
    sink.put_bytes(f"{run_path}/console.log", data)
    if report is not None:
        report.count("log_lines", len(lines))


def _ident(name: str) -> str:
    """The first 8 hex characters of the sha1 of the full name: the suffix given to a colliding name."""
    return hashlib.sha1(name.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]


def _claim_stem(variant: str, taken: set[str], suffixes: list[str]) -> str:
    """A file stem for a variant whose files (stem plus each suffix) are all free in taken; they are then taken.

    Same rule as names.unique_name (base, base__ident, base__ident__2, ...), checked against every file name.
    """
    base = safe_name(variant)
    ident = _ident(variant)
    stem = base
    counter = 1
    while any(f"{stem}{suffix}" in taken for suffix in suffixes):
        stem = f"{base}__{ident}" if counter == 1 else f"{base}__{ident}__{counter}"
        counter += 1
    taken.update(f"{stem}{suffix}" for suffix in suffixes)
    return stem


def _csv_bytes(header: list[str], rows: list[tuple]) -> bytes:
    """The CSV text of a header and rows, with '\\n' line endings."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _log_line(event: dict) -> str:
    """The console line of one log event: ISO UTC time, level and message (one trailing newline removed)."""
    when = (EPOCH + timedelta(milliseconds=int(event.get("timestamp") or 0))).isoformat(timespec="milliseconds")
    when = when.replace("+00:00", "Z")
    level = str(event.get("level") or "")
    message = str(event.get("msg") or "")
    if message.endswith("\n"):
        message = message[:-1]
    return f"{when} {level} {message}"
