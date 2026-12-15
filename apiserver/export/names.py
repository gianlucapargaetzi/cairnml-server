"""Safe names, collision suffixes and archive paths of the export.

Every name written into the archive goes through here, so that a name from the server can never step out of its
folder, hide itself, or overwrite another folder.
"""

DEFAULT_MAX_BYTES = 150


def _cut_utf8(text: str, max_bytes: int) -> str:
    """The longest prefix of text whose UTF-8 encoding has at most max_bytes bytes, cut at a character boundary."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _is_unsafe(ch: str) -> bool:
    """True for a character that must not appear in a folder or file name: slash, NUL and control characters."""
    return ch == "/" or ord(ch) < 32 or ord(ch) == 127


def safe_name(name: str, max_bytes: int = DEFAULT_MAX_BYTES) -> str:
    """A name that is one plain path segment: no slash, NUL or control character, no leading dot, at most max_bytes."""
    text = "".join("_" if _is_unsafe(ch) else ch for ch in name)
    stripped = text.lstrip(".")
    text = "_" * (len(text) - len(stripped)) + stripped
    if not text:
        text = "_"
    return _cut_utf8(text, max_bytes)


def _claim(base: str, taken: set[str]) -> str:
    """base if it is free, else base__2, base__3, ... (the first free one); the result is added to taken."""
    candidate = base
    counter = 2
    while candidate in taken:
        candidate = f"{base}__{counter}"
        counter += 1
    taken.add(candidate)
    return candidate


def unique_name(base: str, ident: str, taken: set[str]) -> str:
    """base if it is free, else base__ident, else base__ident__2, __3, ...; the result is added to taken."""
    if base not in taken:
        taken.add(base)
        return base
    return _claim(f"{base}__{ident}", taken)


def named_dir(name: str, ident: str, taken: set[str], max_bytes: int = DEFAULT_MAX_BYTES) -> str:
    """A folder name for a human name. A name longer than max_bytes is cut and always gets __ident appended."""
    if len(name.encode("utf-8")) > max_bytes:
        return _claim(f"{safe_name(name, max_bytes)}__{ident}", taken)
    return unique_name(safe_name(name, max_bytes), ident, taken)


def run_folder(name: str, run_id: str) -> str:
    """The folder of a run: the safe name of the run and its id."""
    return f"{safe_name(name)}__{run_id}"


def project_path(project_dir: str) -> str:
    """The archive path of a project folder."""
    return f"projects/{project_dir}"


def run_path(project_dir: str, run_dir: str) -> str:
    """The archive path of a run folder inside its project."""
    return f"projects/{project_dir}/runs/{run_dir}"


def dataset_dir(reference_or_name: str) -> str:
    """The folder of a dataset, also the value written as its link in datasets.yaml."""
    return safe_name(reference_or_name)
