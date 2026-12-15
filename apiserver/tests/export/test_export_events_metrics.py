"""Scalar and vector metric series as CSV, and the console log of a run (events_metrics.py)."""

import random
from pathlib import Path

from apiserver.export import layout
from apiserver.export.events_metrics import log_lines, scalar_rows, vector_rows, write_log, write_metrics
from apiserver.export.report import ExportReport
from apiserver.export.sinks import DirectorySink

RUN = "projects/p1/runs/r1"
BASE_TS = 1700000000000  # 2023-11-14T22:13:20Z in epoch milliseconds


def scalar(metric: str, variant: str, it: int, value: float, ts: int | None = None) -> dict:
    """A scalar event as the _source of an Elasticsearch document."""
    return {
        "task": "r1",
        "metric": metric,
        "variant": variant,
        "iter": it,
        "value": value,
        "timestamp": BASE_TS + it if ts is None else ts,
    }


def vector(metric: str, variant: str, it: int, values: list[float]) -> dict:
    """A vector event: its values are stored under value (the legacy values key is renamed on write)."""
    return {"task": "r1", "metric": metric, "variant": variant, "iter": it, "value": values, "timestamp": BASE_TS + it}


def _written(root: Path) -> list[str]:
    """The relative path of every regular file under root."""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _read(root: Path, path: str) -> bytes:
    return (root / path).read_bytes()


def test_two_scalar_series_of_five_iterations_give_two_csv_files(tmp_path: Path) -> None:
    root = tmp_path / "out"
    events = [
        scalar("loss", variant, it, float(it * k)) for k, variant in ((1, "train"), (2, "val")) for it in range(5)
    ]
    sink = DirectorySink(root)
    report = ExportReport()

    write_metrics(sink, RUN, events, [], report)
    sink.close()

    folder = f"{RUN}/metrics/loss"
    assert [p for p in _written(root) if p.startswith(folder)] == [f"{folder}/train.csv", f"{folder}/val.csv"]
    for name in ("train.csv", "val.csv"):
        lines = _read(root, f"{folder}/{name}").split(b"\n")
        assert lines[0] == b"iteration,value,timestamp"
        assert len(lines) == 7  # header, five rows, and the empty piece after the last newline
        assert lines[-1] == b""
        assert b"\r" not in lines[0] + lines[1]
    assert report.to_dict()["counts"]["metric_series"] == 2


def test_one_vector_of_three_elements_at_two_iterations_gives_six_rows(tmp_path: Path) -> None:
    root = tmp_path / "out"
    events = [vector("emb", "x", it, [1.0, 2.0, 3.0]) for it in (0, 1)]
    sink = DirectorySink(root)

    write_metrics(sink, RUN, [], events, ExportReport())
    sink.close()

    lines = _read(root, f"{RUN}/metrics/emb/x.vector.csv").split(b"\n")
    assert lines[0] == b"iteration,index,value,timestamp"
    assert len(lines) == 8  # header, six rows, and the empty piece after the last newline
    assert lines[1] == f"0,0,1.0,{BASE_TS}".encode()
    assert lines[3] == f"0,2,3.0,{BASE_TS}".encode()
    assert lines[4] == f"1,0,1.0,{BASE_TS + 1}".encode()


def test_three_log_lines_come_out_in_time_order_with_iso_times(tmp_path: Path) -> None:
    root = tmp_path / "out"
    events = [
        {"task": "r1", "msg": "third\n", "level": "INFO", "timestamp": BASE_TS + 2000, "worker": "w"},
        {"task": "r1", "msg": "first", "level": "WARNING", "timestamp": BASE_TS, "worker": "w"},
        {"task": "r1", "msg": "second", "level": "ERROR", "timestamp": BASE_TS + 1500, "worker": "w"},
    ]
    sink = DirectorySink(root)
    report = ExportReport()

    write_log(sink, RUN, events, report)
    sink.close()

    assert _read(root, f"{RUN}/console.log") == (
        b"2023-11-14T22:13:20.000Z WARNING first\n"
        b"2023-11-14T22:13:21.500Z ERROR second\n"
        b"2023-11-14T22:13:22.000Z INFO third\n"
    )
    assert report.to_dict()["counts"]["log_lines"] == 3


def test_no_log_events_write_no_console_log(tmp_path: Path) -> None:
    root = tmp_path / "out"
    sink = DirectorySink(root)

    write_log(sink, RUN, [])
    sink.close()

    assert _written(root) == ["SHA256SUMS"]


def test_series_of_1200_iterations_in_shuffled_order_are_written_sorted(tmp_path: Path) -> None:
    root = tmp_path / "out"
    events = [scalar("loss", "train", it, float(it)) for it in range(1200)]
    random.Random(7).shuffle(events)
    sink = DirectorySink(root)

    write_metrics(sink, RUN, events, [], ExportReport())
    sink.close()

    lines = _read(root, f"{RUN}/metrics/loss/train.csv").decode().splitlines()
    assert lines[0] == "iteration,value,timestamp"
    rows = lines[1:]
    assert len(rows) == 1200
    assert [int(row.split(",")[0]) for row in rows] == list(range(1200))


def test_metric_names_that_collide_after_safe_name_get_distinct_folders(tmp_path: Path) -> None:
    root = tmp_path / "out"
    events = [scalar("a/b", "v", 0, 1.0), scalar("a_b", "v", 0, 2.0)]
    sink = DirectorySink(root)

    write_metrics(sink, RUN, events, [], ExportReport())
    sink.close()

    files = [p for p in _written(root) if p.startswith(f"{RUN}/metrics/")]
    assert len(files) == 2
    folders = {path.split("/")[5] for path in files}
    assert len(folders) == 2
    assert "a_b" in folders
    contents = {_read(root, path).decode().splitlines()[1] for path in files}
    assert contents == {"0,1.0,1700000000000", "0,2.0,1700000000000"}


def test_metric_named_with_dot_dot_stays_inside_metrics(tmp_path: Path) -> None:
    root = tmp_path / "out"
    sink = DirectorySink(root)

    write_metrics(sink, RUN, [scalar("../x", "v", 0, 1.0)], [], ExportReport())
    sink.close()

    written = _written(root)
    metric_files = [p for p in written if p.startswith(f"{RUN}/metrics/")]
    assert len(metric_files) == 1
    assert ".." not in metric_files[0].split("/")
    assert all(layout.matches(path) for path in written)


def test_log_lines_sorts_by_timestamp_and_keeps_only_one_trailing_newline() -> None:
    events = [
        {"msg": "b\n\n", "level": "INFO", "timestamp": BASE_TS + 1},
        {"msg": "a", "level": "INFO", "timestamp": BASE_TS},
    ]

    assert log_lines(events) == [
        "2023-11-14T22:13:20.000Z INFO a",
        "2023-11-14T22:13:20.001Z INFO b\n",
    ]


def test_scalar_and_vector_rows_group_by_metric_and_variant() -> None:
    scalars = scalar_rows([scalar("m", "v", 1, 0.5), scalar("m", "v", 0, 0.25), scalar("m", "w", 0, 1.0)])
    vectors = vector_rows([vector("m", "v", 0, [4.0, 5.0])])

    assert scalars[("m", "v")] == [(0, 0.25, BASE_TS), (1, 0.5, BASE_TS + 1)]
    assert vectors[("m", "v")] == [(0, 0, 4.0, BASE_TS), (0, 1, 5.0, BASE_TS)]
