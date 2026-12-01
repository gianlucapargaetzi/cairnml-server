"""Datasets used by a run, repository references and userinfo stripping (used.py)."""

from apiserver.export.used import datasets_used, repository_reference, strip_userinfo


def test_datasets_used_reads_two_aliases_and_fills_a_missing_key_with_empty_string():
    hyperparams = {
        "Datasets": {
            "train/repo": {"value": "owner/train-data"},
            "train/commit": {"value": "abc123"},
            "train/kind": {"value": "dvc"},
            "val/repo": {"value": "owner/val-data"},
            "val/content_hash": {"value": "c1c5f650.dir"},
            "val/kind": {"value": "dvc"},
        },
        "General": {"seed": {"value": "1"}},
    }
    assert datasets_used(hyperparams) == [
        {
            "alias": "train",
            "kind": "dvc",
            "repo": "owner/train-data",
            "commit": "abc123",
            "content_hash": "",
            "storage": "",
            "id": "",
            "reference": "",
        },
        {
            "alias": "val",
            "kind": "dvc",
            "repo": "owner/val-data",
            "commit": "",
            "content_hash": "c1c5f650.dir",
            "storage": "",
            "id": "",
            "reference": "",
        },
    ]


def test_datasets_used_without_section_is_empty():
    assert datasets_used({}) == []
    assert datasets_used({"General": {}}) == []


def test_datasets_used_splits_name_on_last_slash():
    hyperparams = {"Datasets": {"a/b/repo": {"value": "owner/name"}}}
    result = datasets_used(hyperparams)
    assert result[0]["alias"] == "a/b"
    assert result[0]["repo"] == "owner/name"


def test_strip_userinfo_removes_user_and_password_from_https():
    assert strip_userinfo("https://user:pw@host/o/r.git") == "https://host/o/r.git"


def test_strip_userinfo_removes_user_from_ssh_url():
    assert strip_userinfo("ssh://git@host/owner/repo.git") == "ssh://host/owner/repo.git"


def test_strip_userinfo_leaves_scp_style_url_unchanged():
    assert strip_userinfo("git@host:owner/repo.git") == "git@host:owner/repo.git"


def test_strip_userinfo_leaves_plain_https_unchanged():
    assert strip_userinfo("https://host/o/r.git") == "https://host/o/r.git"


def test_repository_reference_https_form():
    assert repository_reference("https://host/owner/repo.git") == {"host": "host", "owner": "owner", "repo": "repo"}


def test_repository_reference_https_form_without_git_suffix_and_with_userinfo():
    assert repository_reference("https://user:pw@host/owner/repo") == {
        "host": "host",
        "owner": "owner",
        "repo": "repo",
    }


def test_repository_reference_ssh_url_form():
    assert repository_reference("ssh://git@host/owner/repo.git") == {"host": "host", "owner": "owner", "repo": "repo"}


def test_repository_reference_scp_form():
    assert repository_reference("git@host:owner/repo.git") == {"host": "host", "owner": "owner", "repo": "repo"}


def test_repository_reference_none_for_other_forms():
    assert repository_reference("not a url") is None
    assert repository_reference("https://host/a/b/c.git") is None


def test_strip_userinfo_in_text_cleans_every_url_inside_a_text():
    from apiserver.export.used import strip_userinfo_in_text

    text = (
        "clone https://x-access-token:ghp_abc@github.com/o/r and ssh://git:pw@host/o/r.git; plain https://h/o and a@b"
    )
    assert (
        strip_userinfo_in_text(text) == "clone https://github.com/o/r and ssh://host/o/r.git; plain https://h/o and a@b"
    )
    assert strip_userinfo_in_text("no url here") == "no url here"
