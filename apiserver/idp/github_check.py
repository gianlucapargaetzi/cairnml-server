"""The check made when a job is submitted. A private repository needs a credential assigned to it, whatever the host; a
public repository needs none. A job whose repository cannot be read is refused at once (it is listed Failed with the
reason), instead of failing later in the agent when it tries to clone. When the repository is read with a GitHub App, on
any host, the commit must be recorded and must exist: the App is asked with its own API address. On github.com a
recorded commit is required for every job."""

from typing import Optional

from apiserver.apierrors import errors
from apiserver.bll import membership, repositories
from apiserver.bll.user_access import server_app
from apiserver.config_repo import config
from apiserver.idp.access_refused import AccessRefused
from apiserver.idp.github import GitHubApp, GitHubError, RepoNotAccessible

# The section of the server README that sets the App up: every refusal below points to it.
GITHUB_APP_DOCS = "https://github.com/gianlucapargaetzi/cairnml-server/blob/main/README.md#github-app"


def check_submission(task, enqueued_by: Optional[str] = None) -> None:
    """Raise when the task's repository cannot be read, or its commit does not exist.

    The repository is recorded for the task's project (bll/repositories.record_use) and read as bll/repositories.resolve
    says for the user who queues the task (``enqueued_by``, else the task's user), the user the job's token is later
    made for: the project owner's assignment, else that user's own, else without a credential when the repository is
    public. The task's user is not consulted when somebody else queues it. An unreachable repository refuses the job at once (it is listed Failed
    with the reason). A host that could not be asked never refuses it. An App that is not installed on the repository is
    an access refusal too: the job is listed Failed with the reason, as when no credential is assigned. The commit is
    looked up only when a GitHub App reads the repository: asking GitHub for it without one would spend the anonymous
    rate limit.
    """
    repository = task.script.repository
    if not repository:
        return
    project = getattr(task, "project", None)
    repo = repositories.record_use_quietly(task.company, repository, "code", task.user, project)
    if repo is None:
        return
    root = membership.root_project(task.company, project) if project else None
    resolution = repositories.resolve(repo, root, enqueued_by or task.user)
    if resolution.state == repositories.UNREACHABLE:
        hint = f" Steps: {GITHUB_APP_DOCS}" if repo.host == "github.com" else ""
        raise AccessRefused(f"{repo.host}/{repo.path}: {resolution.message}{hint}")
    is_app = resolution.entry is not None and resolution.entry.kind == "app"
    if repo.host != "github.com" and not is_app:
        return  # a token or no credential on another host: nothing to look the commit up with
    commit = task.script.version_num
    if not commit:
        raise errors.bad_request.ValidationError(f"no commit is recorded for {repo.path}: commit and push first")
    if not is_app:
        return
    try:
        found = repositories._app_of(resolution.entry).commit_exists(repo.path, commit)
    except RepoNotAccessible:
        hint = f" Steps: {GITHUB_APP_DOCS}" if repo.host == "github.com" else ""
        raise AccessRefused(
            f"{repo.host}/{repo.path}: the GitHub App {resolution.entry.label} is not installed on {repo.path}.{hint}"
        ) from None
    except GitHubError:
        raise errors.bad_request.ValidationError("GitHub could not be reached to check the job") from None
    if not found:
        raise errors.bad_request.ValidationError(
            f"commit not found on GitHub: push it first ({repo.path}@{commit[:8]})"
        )


def build_from_config(find_app=None, make_app=GitHubApp, default_api_url: Optional[str] = None):
    """The server's GitHub App client, from the company access an admin added in the UI (Settings > Access); None when
    no admin has added one. Its ID and key are kept in the database, encrypted, not in the configuration.

    The API address is the one of the access, or else ``default_api_url``, or else the configured one. ``find_app`` and
    ``make_app`` may be replaced by a test; they default to the database lookup and the GitHub client."""
    found = (find_app or server_app)()
    if found is None:
        return None
    entry, key = found
    api_url = entry.api_url or (
        default_api_url if default_api_url is not None else config.get("apiserver.idp.github_api_url")
    )
    return make_app(entry.app_id, key, api_url)
