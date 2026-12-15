"""Tests for the dry-run plan: distinct contents are counted once, and the free-space rule is exact."""

import pytest

from apiserver.export.plan import REQUIRED_FREE_FACTOR, Plan, check_space, estimate, format_plan, human_bytes

SHA_A = "a" * 64
SHA_B = "b" * 64
MD5_A = "c" * 32
MD5_B = "d" * 32


def test_required_free_factor_is_ten_percent_reserve():
    assert REQUIRED_FREE_FACTOR == 1.1


def test_duplicate_datachunks_are_counted_once_with_their_size():
    plan = estimate({}, [(SHA_A, 100), (SHA_A, 100), (SHA_B, 50)], [])

    assert plan.bytes_deduplicated == 150
    assert plan.counts["distinct_files"] == 2
    assert plan.counts["files"] == 3


def test_distinct_sha256_and_md5_are_counted_separately():
    # The same bytes can be a datachunk (sha256) and a DVC object (md5); both are stored, so both count.
    plan = estimate({}, [(SHA_A, 100)], [(MD5_A, 100), (MD5_A, 100)])

    assert plan.bytes_deduplicated == 200
    assert plan.counts["distinct_files"] == 2
    assert plan.counts["files"] == 3


def test_duplicate_dvc_objects_are_counted_once():
    plan = estimate({}, [], [(MD5_A, 40), (MD5_A, 40), (MD5_B, 60)])

    assert plan.bytes_deduplicated == 100
    assert plan.counts["distinct_files"] == 2
    assert plan.counts["files"] == 3


def test_counts_are_passed_through_and_copied():
    given = {"runs": 3}
    plan = estimate(given, [], [])

    assert plan.counts == {"runs": 3, "distinct_files": 0, "files": 0}
    assert given == {"runs": 3}
    assert plan.bytes_deduplicated == 0


def test_check_space_refuses_one_byte_below_the_limit():
    plan = Plan(counts={}, bytes_deduplicated=1000)  # limit is 1100 exactly

    assert check_space(plan, 1099) is not None


def test_check_space_passes_exactly_at_the_limit():
    plan = Plan(counts={}, bytes_deduplicated=1000)

    assert check_space(plan, 1100) is None


def test_check_space_is_exact_for_an_odd_size():
    plan = Plan(counts={}, bytes_deduplicated=15)  # 15 * 1.1 = 16.5, so 16 refuses and 17 passes

    assert check_space(plan, 16) is not None
    assert check_space(plan, 17) is None


def test_check_space_message_names_both_sizes():
    plan = Plan(counts={}, bytes_deduplicated=1536 * 1024 * 1024)
    message = check_space(plan, 1024 * 1024 * 1024)

    assert message is not None
    assert "1.5 GiB" in message
    assert "1.0 GiB" in message
    assert "not enough free space" in message


def test_human_bytes_units():
    assert human_bytes(0) == "0 B"
    assert human_bytes(500) == "500 B"
    assert human_bytes(1536) == "1.5 KiB"
    assert human_bytes(1536 * 1024 * 1024) == "1.5 GiB"


def test_format_plan_lists_counts_sorted_then_size():
    plan = Plan(counts={"runs": 2, "datasets": 1}, bytes_deduplicated=1536)

    assert format_plan(plan).splitlines() == [
        "datasets: 1",
        "runs: 2",
        "size after deduplication: 1.5 KiB (1536 bytes)",
    ]


@pytest.mark.parametrize("free", [0, 10])
def test_check_space_refuses_when_nothing_is_free(free):
    assert check_space(Plan(counts={}, bytes_deduplicated=10), free) is not None
