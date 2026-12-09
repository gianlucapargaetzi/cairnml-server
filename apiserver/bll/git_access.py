"""Which Git credential a job may read its repository with, and the token it gets: the one place that decides it, and
the one place that audits the answer.

A hosted repository (one of the repositories the server records: GitHub or another host) is read as bll/repositories says:
the project owner's assignment, else the user's own, else without a credential when the repository is public. A credential is
used only when it is assigned. Any other address (one that names no hosted repository) has nothing to assign a credential to and
is refused. A refusal says why, in the words the caller shows; the audit records of git_token (issued, public, refused) are
unchanged.
"""

from dataclasses import dataclass
from typing import Any, Optional, Union

from apiserver.apierrors import errors
from apiserver.bll import repositories as repositories_bll
from apiserver.bll.dataset_layout import verify_dataset
from apiserver.idp.audit import record as audit
from apiserver.idp.git_reader import GitReader

HOSTED = "hosted"  # a hosted repository, read with its assigned credential or none
NOT_HOSTED = "not-hosted"  # the address names no hosted repository: no credential can be assigned to it
DATASET_NOT_HOSTED = "dataset-not-hosted"

NOT_HOSTED_REASON = (
    "this address is not a repository the server records, so no credential applies to it. Use an address such as "
    "https://host/owner/name; then you can assign a credential to it"
)


@dataclass(frozen=True)
class Granted:
    answer: dict  # {"token", "expires_at", "username"}
    path: str  # HOSTED
    repo: Any = None  # HOSTED: the repository record
    entry_id: str = ""  # HOSTED: the access record that was used, "" when none
    entry_kind: str = ""  # HOSTED: "app" or "token", "" when none
    warning: str = ""  # HOSTED: why a fallback was used, "" when none


@dataclass(frozen=True)
class Refused:
    reason: str
    path: str
    repo: Any = None


Decision = Union[Granted, Refused]


def _hosted(company: str, repo, project: Optional[str], read_user: str) -> Decision:
    try:
        answer, resolution = repositories_bll.token_for_job(company, repo, project, read_user)
    except errors.bad_request.ValidationError as refused:
        return Refused(reason=str(refused), path=HOSTED, repo=repo)
    entry = resolution.entry
    return Granted(
        answer=answer,
        path=HOSTED,
        repo=repo,
        entry_id=entry.id if entry is not None else "",
        entry_kind=entry.kind if entry is not None else "",
        warning=resolution.warning,
    )


def access_for(
    company: str, repository: str, *, record_user: str, read_user: str, project: Optional[str], dataset: bool = False
) -> Decision:
    """The decision for a repository a task names. ``record_user`` is who the record is made for (the task's user),
    ``read_user`` whose access reads it (the one who queued the task, when there is one). ``dataset`` is set when the
    request names the repository itself (a dataset on a registry), not the task's code."""
    repo = repositories_bll.record_use_quietly(
        company, repository, "dataset" if dataset else "code", record_user, project
    )
    if repo is None:
        if dataset:
            return Refused(reason="the repository is not a hosted git repository", path=DATASET_NOT_HOSTED)
        return Refused(reason=NOT_HOSTED_REASON, path=NOT_HOSTED)
    return _hosted(company, repo, project, read_user)


def issue_for_task(
    company: str,
    actor: str,
    device: Optional[str],
    task,
    task_id: str,
    requested_repository: Optional[str],
    ip: Optional[str],
) -> dict:
    """The git_token answer for a task: decided by access_for, audited as the git_token endpoint always was (issued, public,
    refused). Raises a validation error when the access is refused."""
    repository = requested_repository or (task.script.repository if task.script else None)
    if not repository:
        raise errors.bad_request.ValidationError("the task has no repository")
    read_user = (getattr(getattr(task, "execution", None), "enqueued_by", None)) or task.user
    decision = access_for(
        company,
        repository,
        record_user=task.user,
        read_user=read_user,
        project=task.project,
        dataset=bool(requested_repository),
    )
    if isinstance(decision, Refused):
        if decision.path == DATASET_NOT_HOSTED:
            raise errors.bad_request.ValidationError(decision.reason)
        if decision.path == NOT_HOSTED:
            audit(actor, "git_token.refused", ip=ip, company=company, device=device, task=task_id, reason=decision.reason)
            raise errors.bad_request.ValidationError(decision.reason)
        audit(actor, "git_token.refused", ip=ip, company=company, device=device, task=task_id, reason=decision.reason)
        raise errors.bad_request.ValidationError(decision.reason)
    repo, answer = decision.repo, decision.answer
    if requested_repository and "registry" not in repo.roles and decision.entry_kind == "app":
        try:
            with GitReader(repo.host, answer.get("token"), answer.get("username")) as reader:
                verify_dataset(reader, repo.path)
        except errors.bad_request.ValidationError as refused:
            audit(actor, "git_token.refused", ip=ip, company=company, device=device, task=task_id, reason=str(refused))
            raise
    audit(
        actor,
        "git_token.issued" if answer["token"] else "git_token.public",
        ip=ip,
        company=company,
        device=device,
        task=task_id,
        repo=f"{repo.host}/{repo.path}",
        via="assignment",
        access=decision.entry_id,
        fallback=decision.warning,
    )
    return answer
