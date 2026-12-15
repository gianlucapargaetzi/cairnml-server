"""The layout of the archive: every path pattern the export may write, with what it holds.

``*`` stands for any text inside one path segment (never a slash, never empty), so ``*.json`` is one file name ending
in ``.json``. A trailing ``**`` stands for one or more segments.
"""

from fnmatch import fnmatchcase

LAYOUT: list[tuple[str, str]] = [
    ("README.md", "what the archive is and how to read it"),
    ("export.yaml", "when and how the export ran, its counts, skipped items and runs in progress"),
    ("SHA256SUMS", "sha256 of every regular file in the archive, written last"),
    ("users.yaml", "the users of the server (without credentials)"),
    ("audit.jsonl", "the audit log, one JSON object per line"),
    ("repositories.yaml", "the repositories known to the server (URLs without userinfo)"),
    (".store/*", "content objects, named by algorithm and digest; places link to them"),
    ("projects/*/project.yaml", "one project"),
    ("projects/*/runs/*/run.yaml", "one run: its script, hyperparameters, configuration, status and metrics summary"),
    ("projects/*/runs/*/datasets.yaml", "the datasets a run used, with their versions"),
    ("projects/*/runs/*/uncommitted.patch", "the uncommitted diff the run was started with"),
    ("projects/*/runs/*/console.log", "the console output of the run"),
    ("projects/*/runs/*/metrics/*/*.csv", "one scalar or vector metric series as CSV"),
    ("projects/*/runs/*/plots/*/*.json", "one plot of the run as stored by the server"),
    ("projects/*/runs/*/debug-samples/*/*/*", "a debug sample (image or other file) of the run"),
    ("projects/*/runs/*/artifacts/*/*", "a file of an artifact of the run"),
    ("projects/*/runs/*/artifacts/*/artifact.yaml", "the description of an artifact of the run"),
    ("projects/*/runs/*/models/*/*", "a model file produced by the run"),
    ("projects/*/runs/*/models/*/model.yaml", "the description of a model produced by the run"),
    ("projects/*/models/*/*", "a model file of the project"),
    ("projects/*/models/*/model.yaml", "the description of a model of the project"),
    ("projects/*/reports/*.md", "the text of a report task"),
    ("datasets/*/dataset-info.yaml", "one dataset: its name, repository and storage"),
    ("datasets/*/versions/*/version.yaml", "one version of a dataset: its commit and content hash"),
    ("datasets/*/versions/*/data/**", "the files of one version of a dataset"),
]


def _segments_match(pattern: list[str], path: list[str]) -> bool:
    """True when every pattern segment matches the path segment at the same place (``*`` matches any non-empty text)."""
    return len(pattern) == len(path) and all(s != "" and fnmatchcase(s, p) for p, s in zip(pattern, path))


def matches(path: str) -> bool:
    """True when path is one the export may write according to LAYOUT."""
    parts = path.split("/")
    for pattern, _ in LAYOUT:
        pattern_parts = pattern.split("/")
        if pattern_parts[-1] == "**":
            prefix = pattern_parts[:-1]
            if len(parts) > len(prefix) and _segments_match(prefix, parts[: len(prefix)]) and all(parts[len(prefix) :]):
                return True
        elif _segments_match(pattern_parts, parts):
            return True
    return False
