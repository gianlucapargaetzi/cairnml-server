"""Plots of a run as JSON files, and the references of its debug images, for the export."""

import hashlib
from typing import Iterable

from apiserver.bll.event.event_common import uncompress_plot
from apiserver.export.names import safe_name, unique_name
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink


def _ident(metric: str, variant: str, iteration: object) -> str:
    """A short id of one plot event, used only when two plot names collide."""
    return hashlib.sha1(f"{metric}\0{variant}\0{iteration}".encode("utf-8")).hexdigest()[:8]


def plot_files(events: Iterable[dict]) -> list[tuple[str, bytes]]:
    """The plots as (path under the run, JSON bytes) pairs; a compressed plot is decompressed first.

    Paths are ``plots/<metric>/<variant>[_<iter>].json``. Events without a figure are left out.
    """
    taken: set[str] = set()
    files: list[tuple[str, bytes]] = []
    for event in events:
        event = dict(event)
        uncompress_plot(event)
        figure = event.get("plot_str")
        if figure is None:
            continue
        metric = event.get("metric") or ""
        variant = event.get("variant") or ""
        iteration = event.get("iter")
        stem = safe_name(variant) if iteration is None else f"{safe_name(variant)}_{safe_name(str(iteration))}"
        base = f"{safe_name(metric)}/{stem}"
        claimed = unique_name(base, _ident(metric, variant, iteration), taken)
        files.append((f"plots/{claimed}.json", str(figure).encode("utf-8")))
    return files


def write_plots(sink: Sink, run_path: str, plot_events: Iterable[dict], report: ExportReport) -> None:
    """Write the plots of one run below its folder and count them in the report."""
    files = plot_files(plot_events)
    for path, data in files:
        sink.put_bytes(f"{run_path}/{path}", data)
    report.count("plots", len(files))


def debug_refs(events: Iterable[dict]) -> list[dict]:
    """One reference per debug-image event: its metric, variant, iteration and url (the datachunk address)."""
    return [
        {
            "metric": event.get("metric"),
            "variant": event.get("variant"),
            "iter": event.get("iter"),
            "url": event.get("url"),
        }
        for event in events
    ]
