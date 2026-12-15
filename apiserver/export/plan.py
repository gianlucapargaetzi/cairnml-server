"""The dry-run plan of an export: counts and the size of the distinct contents, and the free-space rule. Pure, no I/O."""

from collections.abc import Iterable
from dataclasses import dataclass

REQUIRED_FREE_FACTOR = 1.1
_UNITS = ("B", "KiB", "MiB", "GiB", "TiB")


@dataclass(frozen=True)
class Plan:
    """What an export would write: item counts and the bytes after each distinct content is counted once."""

    counts: dict[str, int]
    bytes_deduplicated: int


def estimate(
    counts: dict[str, int],
    datachunks: Iterable[tuple[str, int]],
    dvc_objects: Iterable[tuple[str, int]],
) -> Plan:
    """Plan from (sha256, size) datachunks and (md5, size) DVC objects; each distinct hash counts once per space."""
    chunks = list(datachunks)
    objects = list(dvc_objects)
    distinct_sha = dict(chunks)
    distinct_md5 = dict(objects)
    total = dict(counts)
    total["distinct_files"] = len(distinct_sha) + len(distinct_md5)
    total["files"] = len(chunks) + len(objects)
    size = sum(distinct_sha.values()) + sum(distinct_md5.values())
    return Plan(counts=total, bytes_deduplicated=size)


def human_bytes(n: int) -> str:
    """A byte count in binary units with one decimal, such as '1.5 GiB'."""
    value = float(n)
    unit = 0
    while value >= 1024 and unit < len(_UNITS) - 1:
        value /= 1024
        unit += 1
    if unit == 0:
        return f"{n} B"
    return f"{value:.1f} {_UNITS[unit]}"


def check_space(plan: Plan, free_bytes: int) -> str | None:
    """None when free_bytes holds the plan with a 10% reserve, else a message naming both sizes."""
    # Integer arithmetic: free >= size * 1.1 exactly, without float rounding.
    if free_bytes * 10 >= plan.bytes_deduplicated * 11:
        return None
    needed = -(-plan.bytes_deduplicated * 11 // 10)  # ceiling of size * 1.1
    return (
        f"not enough free space: the export needs about {human_bytes(needed)} "
        f"(the data is {human_bytes(plan.bytes_deduplicated)} plus 10% reserve) and {human_bytes(free_bytes)} is free"
    )


def format_plan(plan: Plan) -> str:
    """The plan as text: one 'name: count' line per count, sorted by name, then the size after deduplication."""
    lines = [f"{name}: {plan.counts[name]}" for name in sorted(plan.counts)]
    lines.append(f"size after deduplication: {human_bytes(plan.bytes_deduplicated)} ({plan.bytes_deduplicated} bytes)")
    return "\n".join(lines)
