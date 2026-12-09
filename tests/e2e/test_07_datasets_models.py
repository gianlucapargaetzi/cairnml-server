"""Section 7 of docs/e2e_testing/E2E.md: datasets and models, created on one machine and used on another.

Each step runs in its own process, so a dataset or model is only as good as what the server and the stores kept.
A dataset is a git repository whose files are in the server's dataset bucket; its version is a commit.
"""

import pytest

from support import github as github_support
from support import workspace
from support.api import ApiError
from support.workspace import new_name, run_json

# The six dataset tests publish to a repository on github.com, which needs the GitHub App (E2E.md, "GitHub tests"):
# they are skipped unless CAIRNML_E2E_GITHUB_REPO is set. The two model tests need no GitHub.
github = pytest.mark.github


@pytest.fixture(scope="module")
def dataset(client_home, github_app, project, tmp_path_factory):
    """A dataset published to the test repository, on a branch of its own under e2e/. The branch, the server's record of
    the repository and the App are removed when the module ends, and what is left under the prefix is checked."""
    url = github_app.url
    prefix = github_support.new_branch_prefix()
    api = workspace.device_api(client_home)
    work = tmp_path_factory.mktemp("dataset-source") / "cars-data"
    try:
        made = run_json(
            client_home,
            "dataset_make.py",
            [
                "--url",
                url,
                "--credential",
                github_app.credential,
                "--branch",
                f"{prefix}dataset",
                "--work",
                str(work),
                "--unpushed",
            ],
            timeout=300,
        )
        yield {"made": made, "origin": url}
    finally:
        try:
            removed = run_json(client_home, "dataset_branch_delete.py", ["--url", url, "--prefix", prefix])
        finally:
            # The record goes after the branches: the token to delete them comes through it. A run that used the dataset
            # listed it in its project, and a listed repository is not deleted, so it leaves the project first.
            project_id = api.authed("projects.get_all", {"name": f"^{project}$"})["projects"][0]["id"]
            try:
                api.authed("repositories.unlink", {"ref": url, "project": project_id})
            except ApiError as exc:
                if "is not listed in this project" not in exc.message:  # no run used it: nothing to take out
                    raise
            api.authed("repositories.delete", {"ref": url})
    assert removed["left"] == [], f"branches of this run are left in {github_app.repo}: {removed['left']}"


def fetch(client_home, dataset, commit, extra=()):
    return run_json(
        client_home,
        "dataset_fetch.py",
        [
            "--repo",
            dataset["origin"],
            "--commit",
            commit,
            *extra,
        ],
        timeout=300,
    )


@github
def test_dataset_is_published_in_two_versions(dataset):
    """A dataset is published twice from a git repository.

    Expect: The two versions have different commits, and the second no longer has the image that was removed.
    """
    made = dataset["made"]
    assert made["first"] != made["second"]
    assert "images/sample-2.bin" in made["first_files"]
    assert "images/sample-2.bin" not in made["second_files"]
    assert "images/sample-3.bin" in made["second_files"]


@github
def test_second_machine_gets_the_same_files_and_hashes(client_home, dataset):
    """A second machine gets the same files and hashes.

    Expect: The files fetched in another process equal the version's list, names and hashes, for both versions.
    """
    made = dataset["made"]
    assert fetch(client_home, dataset, made["first"])["files"] == made["first_files"]
    assert fetch(client_home, dataset, made["second"])["files"] == made["second_files"]


@github
def test_an_older_version_keeps_its_deleted_file(client_home, dataset):
    """An older version keeps a file that a later version removed.

    Expect: The first commit still has sample 2 after the second commit removed it.
    """
    made = dataset["made"]
    assert "images/sample-2.bin" in fetch(client_home, dataset, made["first"])["files"]


@github
def test_a_run_records_the_dataset_it_used(client_home, dataset, project):
    """A run records the dataset it used.

    Expect: The run has the repository, the commit and the content hash of the files under its Datasets parameters.
    """
    made = dataset["made"]
    ran = fetch(
        client_home,
        dataset,
        made["second"],
        ["--project", project, "--name", new_name("dataset-run"), "--alias", "cars"],
    )
    api = workspace.device_api(client_home)
    params = api.authed("tasks.get_by_id", {"task": ran["task_id"]})["task"]["hyperparams"]["Datasets"]
    assert params["cars/repo"]["value"] == dataset["origin"]
    assert params["cars/commit"]["value"] == made["second"]
    assert params["cars/content_hash"]["value"] == ran["content_hash"]


@github
def test_a_commit_that_was_not_pushed_is_refused(client_home, dataset, tmp_path):
    """A commit that was not pushed is refused.

    Expect: Fetching a commit that only exists on the author's machine exits with a non-zero code.
    """
    result = workspace.run_raw(
        client_home,
        "dataset_fetch.py",
        [
            "--repo",
            dataset["origin"],
            "--commit",
            dataset["made"]["third"],
        ],
    )
    assert result.returncode != 0
    assert "is not on" in result.output


@github
def test_dataset_fetch_of_an_unknown_commit_fails(client_home, dataset):
    """Fetching an unknown commit fails.

    Expect: The fetch exits with a non-zero code.
    """
    result = workspace.run_raw(client_home, "dataset_fetch.py", ["--repo", dataset["origin"], "--commit", "0" * 40])
    assert result.returncode != 0


@pytest.fixture(scope="module")
def model(client_home, project, tmp_path_factory):
    work = tmp_path_factory.mktemp("model-source")
    published = run_json(
        client_home,
        "model_publish.py",
        [
            "--project",
            project,
            "--name",
            new_name("model"),
            "--work",
            str(work),
        ],
        timeout=300,
    )
    return published


def _s3(keys):
    """A client of the dataset bucket that uses the short-lived keys the server issued."""
    import botocore.session

    return botocore.session.get_session().create_client(
        "s3",
        endpoint_url=keys["endpoint"],
        region_name=keys["region"],
        aws_access_key_id=keys["access_key"],
        aws_secret_access_key=keys["secret_key"],
        aws_session_token=keys["session_token"],
    )


def test_dataset_keys_for_an_enterprise_address_reach_its_own_prefix_and_no_other(client_home):
    """The keys of a dataset on another host reach the prefix with the host in it, in the real object store, and nothing else.

    Expect: An object can be written and read under dataset/<company>/@<host>/<owner>/<name>; the same owner and name on
    github.com, and the old prefix without a host, are refused to these keys; the keys of the github.com address reach both of
    its prefixes.
    """
    from botocore.exceptions import ClientError

    api = workspace.device_api(client_home)
    name = new_name("cars")
    enterprise = api.authed(
        "datachunks.dataset_credentials",
        {"address": f"https://github.zhaw.ch/e2e-owner/{name}", "level": "read_write"},
    )
    own = enterprise["prefix"]
    assert own.split("/")[2:] == ["@github.zhaw.ch", "e2e-owner", name], own
    bucket, store = enterprise["bucket"], _s3(enterprise)
    key = own.removeprefix(f"{bucket}/") + "/probe.txt"
    store.put_object(Bucket=bucket, Key=key, Body=b"enterprise")
    try:
        assert store.get_object(Bucket=bucket, Key=key)["Body"].read() == b"enterprise"
        other = own.replace("@github.zhaw.ch", "@github.com").removeprefix(f"{bucket}/") + "/probe.txt"
        legacy = own.replace("/@github.zhaw.ch", "").removeprefix(f"{bucket}/") + "/probe.txt"
        for refused in (other, legacy):
            with pytest.raises(ClientError) as denied:
                store.put_object(Bucket=bucket, Key=refused, Body=b"no")
            assert denied.value.response["Error"]["Code"] in ("AccessDenied", "403"), denied.value.response
    finally:
        store.delete_object(Bucket=bucket, Key=key)

    # a github.com address reaches its new prefix and the old one, which datasets made before the host was in it name
    github = api.authed(
        "datachunks.dataset_credentials",
        {"address": f"https://github.com/e2e-owner/{name}", "level": "read_write"},
    )
    store = _s3(github)
    new_key = github["prefix"].removeprefix(f"{bucket}/") + "/probe.txt"
    old_key = github["prefix"].replace("/@github.com", "").removeprefix(f"{bucket}/") + "/probe.txt"
    assert new_key != old_key
    for key in (new_key, old_key):
        store.put_object(Bucket=bucket, Key=key, Body=b"github")
        assert store.get_object(Bucket=bucket, Key=key)["Body"].read() == b"github"
        store.delete_object(Bucket=bucket, Key=key)


def test_model_is_listed_under_its_run(client_home, model):
    """A model is listed under the run that produced it.

    Expect: The run's output models include the published model.
    """
    api = workspace.device_api(client_home)
    record = api.authed("tasks.get_by_id", {"task": model["task_id"]})["task"]
    models = record.get("models", {}).get("output", [])
    assert model["model_id"] in [m["model"] for m in models]


def test_model_downloads_intact_on_another_machine(client_home, model):
    """A model downloads intact on another machine.

    Expect: The digest of the downloaded model equals the digest it was published with.
    """
    fetched = run_json(client_home, "model_fetch.py", ["--model-id", model["model_id"]], timeout=300)
    assert fetched["digest"] == model["digest"]
