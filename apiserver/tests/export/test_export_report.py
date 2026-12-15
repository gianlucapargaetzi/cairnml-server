"""Counts, skipped items, runs in progress and exit codes of the export report (report.py)."""

from apiserver.export.report import ExportReport


def test_counts_accumulate_by_kind():
    report = ExportReport()
    report.count("runs")
    report.count("runs", 2)
    report.count("projects")
    assert report.to_dict()["counts"] == {"runs": 3, "projects": 1}


def test_skip_is_recorded_in_order_with_its_reason():
    report = ExportReport()
    report.skip("projects/a/runs/b", "object missing")
    report.skip("datasets/x/versions/v", "no hash")
    assert report.to_dict()["skipped"] == [
        {"item": "projects/a/runs/b", "reason": "object missing"},
        {"item": "datasets/x/versions/v", "reason": "no hash"},
    ]


def test_in_progress_is_recorded_with_run_id_and_name():
    report = ExportReport()
    report.in_progress("r1", "train")
    assert report.to_dict()["in_progress"] == [{"run_id": "r1", "name": "train"}]


def test_empty_report_to_dict():
    assert ExportReport().to_dict() == {"counts": {}, "skipped": [], "in_progress": []}


def test_exit_code_zero_when_not_fatal_and_two_when_fatal():
    report = ExportReport()
    report.skip("x", "y")
    assert report.exit_code(fatal=False) == 0
    assert report.exit_code(fatal=True) == 2
