"""The details of a dataset of our own link to the host that holds its repository (apiserver/bll/repository_details)."""

from types import SimpleNamespace

import pytest

from apiserver.bll import repository_details as details
from apiserver.idp.github import GitHubError


class FakeApp:
    def __init__(self, empty=False):
        self.empty = empty
        self.asked = []

    def default_branch_head(self, path):
        self.asked.append(path)
        if self.empty:
            raise GitHubError("empty repository")
        return "main", "abc123"

    def repository_visible(self, path):
        return True

    def read_file(self, path, name, revision):
        return None

    def list_commits(self, path, branch, count):
        return []

    def commit_exists(self, path, commit):
        return True


@pytest.mark.parametrize(
    "host, path",
    [("github.com", "acme/cars"), ("github.zhaw.ch", "acme/cars"), ("gitlab.example.org", "team/cars")],
)
def test_the_link_of_a_dataset_is_its_own_host_with_content(host, path):
    answer = details.own_details(FakeApp(), SimpleNamespace(host=host, path=path), None)
    assert answer["link"] == f"https://{host}/{path}"
    assert answer["repository"] == path and answer["name"] == "cars"


@pytest.mark.parametrize("host", ["github.com", "github.zhaw.ch"])
def test_the_link_of_a_dataset_whose_repository_has_no_commit_yet_is_its_own_host(host):
    app = FakeApp(empty=True)
    answer = details.own_details(app, SimpleNamespace(host=host, path="acme/cars"), None)
    assert answer["link"] == f"https://{host}/acme/cars" and answer["commits"] == []
    assert app.asked == ["acme/cars"]  # the host reads the path, the link names the host
