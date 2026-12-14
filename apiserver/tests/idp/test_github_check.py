from types import SimpleNamespace
from unittest import TestCase, mock

from apiserver.apierrors import errors
from apiserver.bll import repositories
from apiserver.idp.access_refused import AccessRefused
from apiserver.idp.github import GitHubError, RepoNotAccessible
from apiserver.idp.github_check import GITHUB_APP_DOCS, check_submission


class FakeApp:
    def __init__(self, commit_present=True, failing=False, not_installed=False):
        self.commit_present, self.failing, self.not_installed = commit_present, failing, not_installed

    def commit_exists(self, repo, sha):
        if self.not_installed:
            raise RepoNotAccessible("404")
        if self.failing:
            raise GitHubError("boom")
        return self.commit_present


def task(repository="https://github.com/acme/proj.git", commit="abc123"):
    return SimpleNamespace(
        id="t1",
        company="c1",
        user="u1",
        project="p1",
        script=SimpleNamespace(repository=repository, version_num=commit),
    )


class TestSubmissionCheck(TestCase):
    """The check asks the resolver (tested in tests/bll/test_repositories); here the resolver is faked."""

    def check(self, state=repositories.ASSIGNED, host="github.com", app=None, message="", kind=None, **task_kwargs):
        repo = SimpleNamespace(host=host, path="acme/proj")
        entry = SimpleNamespace(kind=kind or "app", label="App A", api_url=f"https://{host}/api/v3") if (app or kind) else None
        resolution = repositories.Resolution(state, entry, message)
        with (
            mock.patch.object(repositories, "record_use_quietly", return_value=repo),
            mock.patch.object(repositories, "resolve", return_value=resolution),
            mock.patch.object(repositories, "_app_of", return_value=app) as app_of,
            mock.patch("apiserver.bll.membership.root_project", return_value="p1"),
        ):
            check_submission(task(**task_kwargs))
        self.app_of = app_of

    def test_a_repository_read_with_a_credential_and_its_commit_is_accepted(self):
        self.check(app=FakeApp())

    def test_a_missing_commit_is_refused_with_a_clear_message(self):
        with self.assertRaisesRegex(errors.bad_request.ValidationError, "push it first"):
            self.check(app=FakeApp(commit_present=False))

    def test_an_unreachable_repository_is_refused_with_the_reason_and_the_steps(self):
        with self.assertRaises(AccessRefused) as ctx:
            self.check(
                state=repositories.UNREACHABLE, message="The repository is private and no credential is assigned"
            )
        self.assertIn("no credential is assigned", str(ctx.exception))
        self.assertIn(GITHUB_APP_DOCS, str(ctx.exception))

    def test_a_github_repository_without_a_recorded_commit_is_refused(self):
        with self.assertRaises(errors.bad_request.ValidationError):
            self.check(app=FakeApp(), commit=None)

    def test_an_app_that_is_not_installed_fails_the_job_naming_the_app_and_the_repository(self):
        with self.assertRaisesRegex(AccessRefused, "github.com/acme/proj: the GitHub App App A is not installed on acme/proj"):
            self.check(app=FakeApp(not_installed=True))

    def test_an_app_that_is_not_installed_on_another_host_fails_the_job_the_same_way(self):
        with self.assertRaisesRegex(AccessRefused, "github.zhaw.ch/acme/proj: the GitHub App App A is not installed"):
            self.check(host="github.zhaw.ch", app=FakeApp(not_installed=True))

    def test_a_failing_github_call_refuses_the_job(self):
        with self.assertRaises(errors.bad_request.ValidationError):
            self.check(app=FakeApp(failing=True))

    def test_a_repository_cloned_without_a_credential_is_accepted_and_its_commit_is_not_looked_up(self):
        self.check(state=repositories.ANONYMOUS, app=None)

    def test_an_unknown_answer_never_refuses_the_job(self):
        self.check(state=repositories.UNKNOWN, app=None)

    def test_another_host_is_checked_by_the_resolver_only(self):
        self.check(host="gitlab.example.org")
        with self.assertRaises(AccessRefused) as ctx:
            self.check(state=repositories.UNREACHABLE, host="gitlab.example.org", message="private")
        self.assertNotIn(GITHUB_APP_DOCS, str(ctx.exception))

    def test_an_app_on_another_host_checks_the_commit_with_its_own_address(self):
        self.check(host="github.zhaw.ch", app=FakeApp())
        self.assertEqual(self.app_of.call_args.args[0].api_url, "https://github.zhaw.ch/api/v3")
        with self.assertRaisesRegex(errors.bad_request.ValidationError, "push it first"):
            self.check(host="github.zhaw.ch", app=FakeApp(commit_present=False))

    def test_an_app_on_another_host_needs_a_recorded_commit(self):
        with self.assertRaisesRegex(errors.bad_request.ValidationError, "no commit is recorded"):
            self.check(host="github.zhaw.ch", app=FakeApp(), commit=None)

    def test_a_failing_call_to_another_hosts_app_refuses_the_job(self):
        with self.assertRaises(errors.bad_request.ValidationError):
            self.check(host="github.zhaw.ch", app=FakeApp(failing=True))

    def test_a_token_on_another_host_needs_no_commit_and_asks_nothing(self):
        self.check(host="gitlab.example.org", kind="token", commit=None)
        self.app_of.assert_not_called()

    def test_a_github_repository_read_with_a_token_still_needs_a_recorded_commit(self):
        with self.assertRaisesRegex(errors.bad_request.ValidationError, "no commit is recorded"):
            self.check(kind="token", commit=None)

    def test_no_repository_is_not_checked(self):
        with mock.patch.object(repositories, "record_use_quietly") as record:
            check_submission(task(repository=""))
        record.assert_not_called()

    def test_an_address_that_names_no_hosted_repository_is_not_checked(self):
        with mock.patch.object(repositories, "record_use_quietly", return_value=None):
            check_submission(task(repository="/home/me/code"))


def test_the_client_is_built_from_the_admin_access_and_its_address_is_the_access_or_the_configured_one():
    from types import SimpleNamespace

    from apiserver.idp.github_check import build_from_config

    made = []

    def make_app(app_id, key, api_url):
        made.append((app_id, key, api_url))
        return "client"

    with_address = SimpleNamespace(app_id="1", api_url="https://ghe.example/api")
    assert build_from_config(find_app=lambda: (with_address, "k"), make_app=make_app) == "client"
    without = SimpleNamespace(app_id="2", api_url="")
    build_from_config(find_app=lambda: (without, "k2"), make_app=make_app, default_api_url="https://api.github.com")
    assert made == [("1", "k", "https://ghe.example/api"), ("2", "k2", "https://api.github.com")]
    assert build_from_config(find_app=lambda: None, make_app=make_app) is None
