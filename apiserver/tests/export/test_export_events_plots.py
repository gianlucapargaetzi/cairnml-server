"""Plot files and debug-image references of the export (events_plots.py)."""

import base64
import json
import zlib
from pathlib import Path

from apiserver.export import layout
from apiserver.export.events_plots import debug_refs, plot_files, write_plots
from apiserver.export.report import ExportReport
from apiserver.export.sinks import DirectorySink

RUN = "projects/proj/runs/run__abc"
FIGURE = {"data": [{"type": "scatter", "y": [1, 2, 3]}], "layout": {"title": {"text": "loss"}}}


def _figure_str() -> str:
    return json.dumps(FIGURE, sort_keys=True)


def _plot_str_event(metric: str = "loss", variant: str = "train", iteration: int = 1) -> dict:
    return {
        "task": "abc",
        "type": "plot",
        "metric": metric,
        "variant": variant,
        "iter": iteration,
        "plot_str": _figure_str(),
    }


def _plot_data_event(metric: str = "loss", variant: str = "val", iteration: int = 2) -> dict:
    compressed = base64.b64encode(zlib.compress(_figure_str().encode())).decode()
    return {
        "task": "abc",
        "type": "plot",
        "metric": metric,
        "variant": variant,
        "iter": iteration,
        "plot_data": compressed,
    }


def test_plot_str_event_gives_the_stored_figure_as_json():
    files = plot_files([_plot_str_event()])

    assert len(files) == 1
    path, data = files[0]
    assert path.startswith("plots/loss/")
    assert path.endswith(".json")
    assert data == _figure_str().encode("utf-8")
    assert json.loads(data) == FIGURE


def test_plot_data_event_is_decompressed_to_the_same_figure():
    files = plot_files([_plot_data_event()])

    assert len(files) == 1
    _, data = files[0]
    assert data == _figure_str().encode("utf-8")
    assert json.loads(data) == FIGURE


def test_plot_events_are_not_mutated():
    event = _plot_data_event()
    before = dict(event)

    plot_files([event])

    assert event == before


def test_two_iterations_of_the_same_plot_get_different_files():
    files = plot_files([_plot_str_event(iteration=1), _plot_str_event(iteration=2)])

    paths = [path for path, _ in files]
    assert len(set(paths)) == 2
    assert all(path.startswith("plots/loss/") for path in paths)


def test_metric_name_with_dots_and_slashes_stays_inside_plots():
    files = plot_files([_plot_str_event(metric="../x", variant="../../etc")])

    assert len(files) == 1
    path, _ = files[0]
    parts = path.split("/")
    assert parts[0] == "plots"
    assert len(parts) == 3
    assert all(part not in ("", ".", "..") for part in parts)
    assert not path.startswith("/")


def test_debug_refs_return_metric_variant_iter_and_url():
    events = [
        {
            "task": "abc",
            "type": "training_debug_image",
            "metric": "img",
            "variant": "a",
            "iter": 3,
            "url": "datachunk://debug/abc/x.png",
        },
    ]

    refs = debug_refs(events)

    assert refs == [{"metric": "img", "variant": "a", "iter": 3, "url": "datachunk://debug/abc/x.png"}]
    assert set(refs[0]) == {"metric", "variant", "iter", "url"}


def test_write_plots_writes_files_under_the_run_and_counts_them(tmp_path: Path):
    sink = DirectorySink(tmp_path)
    report = ExportReport()

    write_plots(sink, RUN, [_plot_str_event(iteration=1), _plot_data_event()], report)
    sink.close()

    written = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / RUN).rglob("*.json"))
    assert len(written) == 2
    assert all(layout.matches(path) for path in written)
    assert report.to_dict()["counts"]["plots"] == 2
    for path in written:
        assert json.loads((tmp_path / path).read_bytes()) == FIGURE


def test_a_corrupt_plot_is_skipped_on_its_own_and_recorded(tmp_path: Path):
    from apiserver.export.report import ExportReport
    from apiserver.export.sinks import DirectorySink

    good = {"metric": "roc", "variant": "a", "iter": 0, "plot_str": '{"data": []}'}
    corrupt = {"metric": "roc", "variant": "b", "iter": 0, "plot_data": "not-base64-zlib"}
    empty = {"metric": "roc", "variant": "c", "iter": 0}
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    write_plots(sink, "projects/p/runs/r", [corrupt, good, empty], report)
    sink.close()

    written = sorted(p.name for p in (tmp_path / "out").rglob("*.json"))
    assert written == ["a_0.json"]
    skipped = {item["item"] for item in report.to_dict()["skipped"]}
    assert skipped == {"plot roc/b (iteration 0)", "plot roc/c (iteration 0)"}
    assert report.to_dict()["counts"]["plots"] == 1
