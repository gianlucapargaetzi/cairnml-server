"""Safe names, collision suffixes and archive paths of the export (names.py)."""

from apiserver.export.names import dataset_dir, named_dir, project_path, run_folder, run_path, safe_name, unique_name


def test_safe_name_replaces_slash_nul_and_control_characters():
    assert safe_name("a/b\x00c\x1fd\x7fe") == "a_b_c_d_e"


def test_safe_name_replaces_leading_dot_so_hidden_names_are_visible():
    assert safe_name(".hidden") == "_hidden"


def test_safe_name_refuses_dot_dot():
    assert safe_name("..") == "__"


def test_safe_name_of_empty_string_is_underscore():
    assert safe_name("") == "_"


def test_safe_name_cuts_a_300_byte_name_to_150_bytes():
    result = safe_name("a" * 300)
    assert len(result.encode("utf-8")) == 150
    assert result == "a" * 150


def test_safe_name_cuts_multibyte_name_at_a_utf8_boundary():
    # 149 ASCII bytes followed by one 2-byte character: 151 bytes, cut to 150 must drop the whole character
    result = safe_name("a" * 149 + "é")
    assert result == "a" * 149
    assert len(result.encode("utf-8")) == 149


def test_unique_name_returns_base_when_free_and_records_it():
    taken: set[str] = set()
    assert unique_name("x", "id1", taken) == "x"
    assert "x" in taken


def test_unique_name_collision_suffix_twice():
    taken = {"x"}
    assert unique_name("x", "id1", taken) == "x__id1"
    assert unique_name("x", "id1", taken) == "x__id1__2"
    assert unique_name("x", "id1", taken) == "x__id1__3"
    assert {"x", "x__id1", "x__id1__2", "x__id1__3"} <= taken


def test_named_dir_uses_safe_name_when_free():
    taken: set[str] = set()
    assert named_dir("my/project", "p1", taken) == "my_project"


def test_named_dir_appends_id_on_collision():
    taken = {"my_project"}
    assert named_dir("my/project", "p1", taken) == "my_project__p1"


def test_named_dir_for_a_name_longer_than_max_bytes_appends_the_id():
    taken: set[str] = set()
    result = named_dir("b" * 200, "abc123", taken, max_bytes=150)
    assert result == "b" * 150 + "__abc123"
    assert result in taken


def test_named_dir_long_name_with_taken_result_gets_suffix():
    long_name = "b" * 200
    taken = {"b" * 150 + "__abc123"}
    assert named_dir(long_name, "abc123", taken, max_bytes=150) == "b" * 150 + "__abc123__2"


def test_run_folder_joins_safe_name_and_run_id():
    assert run_folder("train/v1", "r9") == "train_v1__r9"


def test_project_and_run_paths():
    assert project_path("demo") == "projects/demo"
    assert run_path("demo", "train__r9") == "projects/demo/runs/train__r9"


def test_dataset_dir_is_safe_name_of_the_reference():
    assert dataset_dir("owner/name") == "owner_name"
