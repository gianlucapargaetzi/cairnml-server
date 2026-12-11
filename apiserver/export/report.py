"""The report of one export run: counts, skipped items, and runs that were in progress when the export stopped."""


class ExportReport:
    """Collects what the export wrote, what it skipped and why, and which runs were still in progress."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._skipped: list[dict[str, str]] = []
        self._in_progress: list[dict[str, str]] = []

    def count(self, kind: str, n: int = 1) -> None:
        """Add n to the count of one kind of item."""
        self._counts[kind] = self._counts.get(kind, 0) + n

    def skip(self, item: str, reason: str) -> None:
        """Record an item that was not exported, with the reason."""
        self._skipped.append({"item": item, "reason": reason})

    def in_progress(self, run_id: str, name: str) -> None:
        """Record a run whose state was not final when it was exported."""
        self._in_progress.append({"run_id": run_id, "name": name})

    def to_dict(self) -> dict:
        """The report as plain data, for export.yaml and the console."""
        return {
            "counts": dict(self._counts),
            "skipped": [dict(item) for item in self._skipped],
            "in_progress": [dict(item) for item in self._in_progress],
        }

    def exit_code(self, fatal: bool) -> int:
        """0 when the export completed, 2 when a fatal error ended it."""
        return 2 if fatal else 0
