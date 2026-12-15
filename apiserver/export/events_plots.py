"""Plots of a run as JSON files, and the references of its debug images, for the export."""

import hashlib
import zlib
from collections.abc import Callable
from typing import Iterable

from apiserver.bll.event.event_common import uncompress_plot
from apiserver.export.names import safe_name, unique_name
from apiserver.export.report import ExportReport
from apiserver.export.sinks import Sink


def _ident(metric: str, variant: str, iteration: object) -> str:
    """A short id of one plot event, used only when two plot names collide."""
    return hashlib.sha1(f"{metric}\0{variant}\0{iteration}".encode("utf-8")).hexdigest()[:8]


def plot_files(events: Iterable[dict], on_skip: Callable[[str, str], None] | None = None) -> list[tuple[str, bytes]]:
    """The plots as (path under the run, JSON bytes) pairs; a compressed plot is decompressed first.

    Paths are ``plots/<metric>/<variant>[_<iter>].json``. A plot that has no figure, or whose figure cannot be
    decompressed, is left out and reported through ``on_skip(item, reason)``.
    """
    taken: set[str] = set()
    files: list[tuple[str, bytes]] = []
    for event in events:
        event = dict(event)
        metric = event.get("metric") or ""
        variant = event.get("variant") or ""
        iteration = event.get("iter")
        item = f"plot {metric}/{variant} (iteration {iteration})"
        try:
            uncompress_plot(event)
        except (zlib.error, ValueError) as ex:  # binascii.Error is a ValueError
            if on_skip:
                on_skip(item, f"the plot could not be decompressed: {ex}")
            continue
        figure = event.get("plot_str")
        if figure is None:
            if on_skip:
                on_skip(item, "the event holds no figure")
            continue
        stem = safe_name(variant) if iteration is None else f"{safe_name(variant)}_{safe_name(str(iteration))}"
        base = f"{safe_name(metric)}/{stem}"
        claimed = unique_name(base, _ident(metric, variant, iteration), taken)
        files.append((f"plots/{claimed}.json", str(figure).encode("utf-8")))
    return files


def write_plots(sink: Sink, run_path: str, plot_events: Iterable[dict], report: ExportReport) -> None:
    """Write the plots of one run below its folder and count them in the report."""
    files = plot_files(plot_events, on_skip=report.skip)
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
