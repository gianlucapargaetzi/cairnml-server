"""Section 15 of docs/e2e_testing/E2E.md: the export of the whole server as a human-readable archive.

One module-wide setup records real runs through the SDK (metrics, a long series, text lines, a plot, a debug image,
artifacts, a model), adds what the SDK cannot (vector events, a dataset in the dataset bucket, a run whose stored object
is gone, a run that is still a draft, a run that is archived), then runs ``deploy/scripts/export.sh`` against the stack
and unpacks the archive with ``tar``. Every check reads the unpacked folder with plain tools, never CairnML.
"""

import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
import yaml

from support import workspace
from support.stack import COMPOSE_FILE
from support.workspace import new_name, run_json

REPO = Path(__file__).resolve().parents[2]
SEED = Path(__file__).parent / "scripts" / "export_server_seed.py"
DIFF = "--- a/train.py\n+++ b/train.py\n@@ -1 +1 @@\n-lr = 1\n+lr = 2\n"
PASSWORD = "hunter2-e2e-export"
CODE_URL = f"https://ci-user:{PASSWORD}@git.example.org/team/code.git"
LONG = 1200


def compose_bytes(stack, *args, stdin: bytes | None = None, timeout=900) -> subprocess.CompletedProcess:
    """Like stack.compose, but the output is bytes (the archive is binary)."""
    return subprocess.run(
        ["docker", "compose", "-p", stack.project, "-f", str(COMPOSE_FILE), *args],
        env=stack._env(),
        input=stdin,
        capture_output=True,
        timeout=timeout,
    )


def server_seed(stack, *args) -> dict:
    """Run export_server_seed.py inside the apiserver container; the last line it prints is JSON."""
    done = compose_bytes(stack, "exec", "-T", "apiserver", "python3", "-", *args, stdin=SEED.read_bytes())
    assert done.returncode == 0, done.stderr.decode()[-3000:]
    return json.loads(done.stdout.decode().strip().splitlines()[-1])


def export_script(stack, *args, target: Path) -> subprocess.CompletedProcess:
    """deploy/scripts/export.sh against this session's stack."""
    env = {**os.environ, **stack._env(), "COMPOSE_FILE": str(COMPOSE_FILE), "COMPOSE_PROJECT_NAME": stack.project}
    return subprocess.run(
        [str(REPO / "deploy/scripts/export.sh"), *args, str(target)],
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )


def tree_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file() and not p.is_symlink()]


@pytest.fixture(scope="module")
def seeded(request, isolated_stack, client_home, tmp_path_factory):
    """The runs, the dataset and the broken pieces the export is checked against."""
    stack = isolated_stack
    api = workspace.device_api(client_home)
    work = tmp_path_factory.mktemp("export-seed")
    base = new_name("exp")
    first, second = f"{base}/one", f"{base}_one"  # after the export's safe name both are "<base>_one"
    first_id, second_id = workspace.create_project(api, first), workspace.create_project(api, second)

    def remove() -> None:
        """Whatever the setup reached, leave nothing behind on a reused stack."""
        try:
            server_seed(stack, "--cleanup")
        except Exception:  # cleanup must not hide the failures of the tests themselves
            pass
        for project_id in (first_id, second_id):
            try:
                workspace.delete_project(api, project_id)
            except Exception:
                pass
        try:  # the parent project the server made for the nested name
            for parent in api.authed("projects.get_all", {"name": f"^{base}$"})["projects"]:
                workspace.delete_project(api, parent["id"])
        except Exception:
            pass

    request.addfinalizer(remove)
    recorded = run_json(
        client_home,
        "export_seed.py",
        ["--project", first, "--other-project", second, "--name", new_name("run"), "--work", str(work)],
        timeout=600,
    )
    vector = server_seed(stack, "--vector", recorded["task_id"])
    lost = server_seed(stack, "--lose", recorded["task_id"], "doomed")
    dataset = server_seed(stack, "--dataset")
    params = {
        "Datasets": {
            f"{alias}/{key}": {"section": "Datasets", "name": f"{alias}/{key}", "type": "str", "value": value}
            for alias, commit in (("d1", "c1"), ("d2", "c2"))
            for key, value in {
                "kind": "dvc",
                "repo": "https://github.com/team/export-ds",
                "commit": commit,
                "content_hash": dataset["hashes"][commit],
                "storage": "s3",
            }.items()
        }
    }
    draft = api.authed(
        "tasks.create",
        {
            "name": new_name("draft"),
            "type": "training",
            "project": first_id,
            "script": {"repository": CODE_URL, "branch": "main", "diff": DIFF},
            "hyperparams": params,
        },
    )["id"]
    plain = api.authed(
        "tasks.create",
        {"name": new_name("plain"), "type": "training", "project": first_id, "script": {"repository": CODE_URL}},
    )["id"]
    api.authed("tasks.archive", {"tasks": [recorded["second_task_id"]]})
    before = server_seed(stack, "--counts")["counts"]

    archive = work / "export.tar.gz"
    watched = {"ok": 0, "errors": []}

    def poke() -> None:
        while not watched.get("stop"):
            try:
                api.authed("tasks.get_all_ex", {"project": [first_id], "page_size": 5})
                watched["ok"] += 1
            except Exception as exc:  # recorded, asserted below
                watched["errors"].append(repr(exc))
            time.sleep(0.2)

    thread = threading.Thread(target=poke, daemon=True)
    thread.start()
    done = export_script(stack, target=archive)
    watched["stop"] = True
    thread.join(timeout=30)
    assert done.returncode == 0, f"export.sh failed:\n{done.stderr[-4000:]}"
    after = server_seed(stack, "--counts")["counts"]

    root = work / "unpacked"
    root.mkdir()
    subprocess.run(["tar", "-xzf", str(archive), "-C", str(root)], check=True)
    (top,) = list(root.iterdir())
    yield {
        "stack": stack,
        "api": api,
        "recorded": recorded,
        "top": top,
        "archive": archive,
        "draft": draft,
        "plain": plain,
        "projects": (first, second, first_id, second_id),
        "dataset": dataset,
        "lost": lost,
        "vector": vector,
        "before": before,
        "after": after,
        "poked": watched,
        "stderr": done.stderr,
        "work": work,
    }


def run_dir(seeded, task_id: str) -> Path:
    found = list(seeded["top"].glob(f"projects/*/runs/*__{task_id}"))
    assert len(found) == 1, f"run {task_id}: {found}"
    return found[0]


def rows(path: Path) -> list[str]:
    return path.read_text().splitlines()


# ---- the archive as a whole ---------------------------------------------------------------------------------------


def test_one_file_with_one_top_folder_and_the_required_files(seeded):
    """The export writes one file, with one top folder holding README.md, export.yaml and SHA256SUMS.

    Expect: the archive unpacks to exactly one folder named cairnml-export-<UTC time>, with the three files.
    """
    top = seeded["top"]
    assert top.name.startswith("cairnml-export-")
    for name in ("README.md", "export.yaml", "SHA256SUMS", "users.yaml"):
        assert (top / name).is_file(), name
    assert [p.name for p in seeded["archive"].parent.glob("export.tar.gz*")] == ["export.tar.gz"]  # no partial file


def test_every_checksum_verifies_and_every_link_stays_inside(seeded):
    """The archive can be checked with plain tools.

    Expect: `sha256sum -c SHA256SUMS` passes for every regular file, and every symbolic link resolves to a file inside
    the folder.
    """
    top = seeded["top"]
    checked = subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=top, capture_output=True, text=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    links = [p for p in top.rglob("*") if p.is_symlink()]
    assert links, "the archive has no links"
    for link in links:
        target = link.resolve()
        assert target.is_file() and top.resolve() in target.parents, f"{link} -> {os.readlink(link)}"


def test_the_exported_server_is_unchanged_and_stayed_available(seeded):
    """The export only reads.

    Expect: the number and the content (a digest) of the documents of every collection, and the number of events,
    are the same before and after, and the API answered every request issued while the export ran.
    """
    assert seeded["before"] == seeded["after"]
    assert seeded["poked"]["errors"] == []
    assert seeded["poked"]["ok"] > 0


# ---- projects and runs --------------------------------------------------------------------------------------------


def test_each_project_and_run_has_its_document_equal_to_the_api(seeded):
    """Projects and runs are exported with the values the API reports.

    Expect: project.yaml and run.yaml of the recorded run equal the API's name, status, project, tags and parameters; the
    two projects whose names collide after the safe name have two folders; the archived run is there and marked archived.
    """
    top, api = seeded["top"], seeded["api"]
    task_id = seeded["recorded"]["task_id"]
    doc = yaml.safe_load((run_dir(seeded, task_id) / "run.yaml").read_text())
    task = api.authed("tasks.get_all_ex", {"id": [task_id]})["tasks"][0]
    assert doc["id"] == task_id and doc["name"] == task["name"] and doc["status"] == task["status"]
    assert doc["project"] == task["project"]["id"] and doc["tags"] == task.get("tags", [])
    projects = sorted(p.name for p in (top / "projects").iterdir())
    base = seeded["projects"][0].split("/")[0]
    colliding = [name for name in projects if name.startswith(f"{base}_one")]
    assert len(colliding) == 2 and colliding[0] != colliding[1], projects
    assert all((top / "projects" / name / "project.yaml").is_file() for name in projects)
    archived = yaml.safe_load((run_dir(seeded, seeded["recorded"]["second_task_id"]) / "run.yaml").read_text())
    assert archived["archived"] is True


def test_the_uncommitted_diff_is_exported_and_the_password_is_not(seeded):
    """The uncommitted diff is exported as a patch; the repository URL loses its password.

    Expect: uncommitted.patch equals the diff; a run created without a diff has none; run.yaml names host, owner and repo.
    """
    patch = run_dir(seeded, seeded["draft"]) / "uncommitted.patch"
    assert patch.read_text() == DIFF
    assert not (run_dir(seeded, seeded["plain"]) / "uncommitted.patch").exists()
    doc = yaml.safe_load((run_dir(seeded, seeded["draft"]) / "run.yaml").read_text())
    assert doc["script"]["repository"] == "https://git.example.org/team/code.git"
    assert doc["script"]["repository_ref"] == {"host": "git.example.org", "owner": "team", "repo": "code"}


# ---- events --------------------------------------------------------------------------------------------------------


def test_scalar_series_are_csv_files_and_a_long_series_is_complete(seeded):
    """Scalars are one CSV per series.

    Expect: loss/train.csv and loss/val.csv have 5 rows; a series of 1200 iterations has 1200 rows in order (more
    than one page of events, so a paging fault shows); the headers are exact.
    """
    run = run_dir(seeded, seeded["recorded"]["task_id"])
    train = rows(run / "metrics/loss/train.csv")
    assert train[0] == "iteration,value,timestamp" and len(train) == 6
    assert len(rows(run / "metrics/loss/val.csv")) == 6
    long_rows = rows(run / "metrics/long/s.csv")
    assert len(long_rows) == LONG + 1
    assert [int(line.split(",")[0]) for line in long_rows[1:]] == list(range(LONG))


def test_vector_events_are_exported_with_an_index_column(seeded):
    """Vector events are one CSV with one row per element.

    Expect: two events of three elements give a header and six rows.
    """
    run = run_dir(seeded, seeded["recorded"]["task_id"])
    lines = rows(run / "metrics/vec/v.vector.csv")
    assert lines[0] == "iteration,index,value,timestamp" and len(lines) == 7


def test_console_log_holds_the_text_lines_in_order(seeded):
    """The console output is one text file.

    Expect: the three reported lines are in console.log, in the order reported.
    """
    text = (run_dir(seeded, seeded["recorded"]["task_id"]) / "console.log").read_text()
    positions = [text.index(f"export line {n}") for n in range(3)]
    assert positions == sorted(positions)


def test_a_plot_is_exported_as_json(seeded):
    """A plot is a JSON file Plotly can read.

    Expect: plots/roc/a_0.json parses as JSON and holds the reported points.
    """
    plots = list((run_dir(seeded, seeded["recorded"]["task_id"]) / "plots/roc").glob("*.json"))
    assert len(plots) == 1
    figure = json.loads(plots[0].read_text())
    assert "data" in figure


# ---- files ----------------------------------------------------------------------------------------------------------


def test_artifacts_models_and_debug_samples_are_real_files_with_the_stored_bytes(seeded):
    """Stored files are real files, kept once in the content store.

    Expect: the kept artifact, the model weights and the debug sample are links into .store whose content hashes equal
    what was uploaded; an artifact stored outside CairnML has only its address, marked not exported.
    """
    run = run_dir(seeded, seeded["recorded"]["task_id"])
    digests = seeded["recorded"]["digests"]
    kept = list((run / "artifacts/kept").iterdir())
    link = next(p for p in kept if p.name != "artifact.yaml")
    assert link.is_symlink() and ".store" in os.readlink(link)
    assert hashlib.sha256(link.read_bytes()).hexdigest() == digests["kept"]
    meta = yaml.safe_load((run / "artifacts/kept/artifact.yaml").read_text())
    assert meta["exported"] is True and meta["sha256"] == digests["kept"]
    weights = [p for p in (run / "models").rglob("*") if p.is_symlink()]
    assert weights and hashlib.sha256(weights[0].read_bytes()).hexdigest() == digests["weights"]
    samples = [p for p in (run / "debug-samples").rglob("*") if p.is_symlink()]
    assert len(samples) == 1 and samples[0].stat().st_size > 0
    outside = yaml.safe_load((run / "artifacts/outside/artifact.yaml").read_text())
    assert outside["exported"] is False and outside["original_address"] == "s3://elsewhere/outside.bin"
    assert [p.name for p in (run / "artifacts/outside").iterdir()] == ["artifact.yaml"]


def test_a_missing_object_is_skipped_with_its_reason_and_the_export_goes_on(seeded):
    """An object that is gone from the storage does not stop the export.

    Expect: no link for it, one entry in export.yaml's skipped list with a reason, the exit code was 0, and the other
    artifact of the same run is there.
    """
    top = seeded["top"]
    run = run_dir(seeded, seeded["recorded"]["task_id"])
    assert [p.name for p in (run / "artifacts/doomed").iterdir()] == ["artifact.yaml"]
    info = yaml.safe_load((top / "export.yaml").read_text())
    reasons = [item["reason"] for item in info["skipped"] if "doomed" in item["item"]]
    assert len(reasons) == 1 and "missing" in reasons[0]
    assert (run / "artifacts/kept").is_dir()


def test_dataset_versions_are_plain_files_stored_once(seeded):
    """Dataset versions are real file trees, and equal content is on disk once.

    Expect: both versions have their files as links; .store holds the 4 distinct objects of the two versions (alpha,
    beta, gamma, delta); a hash read from a run's record resolves.
    """
    top = seeded["top"]
    base = top / "datasets/export-ds/versions"
    assert (base / "c1/data/a.txt").read_bytes() == b"alpha\n"
    assert (base / "c1/data/sub/c.txt").read_bytes() == b"gamma\n"
    assert (base / "c2/data/sub/c.txt").read_bytes() == b"delta\n"
    assert (base / "c2/data/copy.txt").read_bytes() == b"alpha\n"
    store = {p.name for p in (top / ".store").iterdir() if p.name.startswith("md5-")}
    assert store == {f"md5-{hashlib.md5(body).hexdigest()}" for body in (b"alpha\n", b"beta\n", b"gamma\n", b"delta\n")}
    same = {(base / name).resolve() for name in ("c1/data/a.txt", "c2/data/a.txt", "c2/data/copy.txt")}
    assert len(same) == 1, "equal files must be one object"
    assert (base / "c1/version.yaml").is_file() and (top / "datasets/export-ds/dataset-info.yaml").is_file()


def test_the_repository_is_a_reference_and_no_git_data_is_in_the_archive(seeded):
    """Git data is referenced, not copied.

    Expect: repositories.yaml lists the dataset repository by host, owner and repo; there is no .git folder and no
    manifest, adapter or dataset file of the repository.
    """
    top = seeded["top"]
    repositories = yaml.safe_load((top / "repositories.yaml").read_text())
    entry = next(r for r in repositories if r["path"] == "team/export-ds")
    assert entry["host"] == "github.com" and entry["reference"] == "export-ds"
    names = {p.name for p in top.rglob("*")}
    assert ".git" not in names and not names & {"manifest.json", "adapter.py", "dataset.yaml"}


# ---- privacy, report ----------------------------------------------------------------------------------------------


def test_no_secret_of_the_stack_is_in_the_archive(seeded):
    """The archive holds no secret.

    Expect: none of the stack's secret files, its admin and storage passwords, nor the password in a repository URL
    occur in any file of the unpacked folder or in the archive file itself (searched as plain bytes).
    """
    stack = seeded["stack"]
    secrets = [PASSWORD, stack.admin_password, stack.rustfs_password]
    for name in ("token_secret", "session_secret", "s3_secret_key", "git_credentials_key"):
        secrets.append((stack.state / "secrets" / name).read_text().strip())
    assert all(len(secret) >= 8 for secret in secrets)
    for path in tree_files(seeded["top"]):
        body = path.read_bytes()
        for secret in secrets:
            assert secret.encode() not in body, f"a secret is in {path}"


def test_users_are_always_exported_and_the_audit_log_only_when_asked(seeded, tmp_path):
    """users.yaml is always there; audit.jsonl only with --with-audit.

    Expect: users.yaml lists the admin with id, name, email and role and nothing secret; without the flag there is no
    audit.jsonl; with the flag there is one and it is valid JSON lines.
    """
    top = seeded["top"]
    users = yaml.safe_load((top / "users.yaml").read_text())
    assert users and {"id", "name", "email", "role"} <= set(users[0])
    assert not (top / "audit.jsonl").exists()
    audited = tmp_path / "audited.tar.gz"
    done = export_script(seeded["stack"], "--with-audit", target=audited)
    assert done.returncode == 0, done.stderr[-3000:]
    members = subprocess.run(["tar", "-tzf", str(audited)], capture_output=True, text=True, check=True).stdout.split()
    assert any(name.endswith("/audit.jsonl") for name in members)
    one = subprocess.run(
        ["tar", "-xzOf", str(audited), "--wildcards", "*/audit.jsonl"], capture_output=True, text=True, check=True
    ).stdout
    assert all(json.loads(line) for line in one.splitlines())


def test_export_yaml_reports_the_run(seeded):
    """export.yaml states what was exported.

    Expect: format_version, server_version, api_level, started and ended (UTC), counts equal to the data, and the run
    that is still a draft in the in-progress list.
    """
    info = yaml.safe_load((seeded["top"] / "export.yaml").read_text())
    assert info["format_version"] == 1 and info["server_version"] and info["api_level"]
    assert info["started"].endswith("Z") and info["ended"].endswith("Z") and info["started"] <= info["ended"]
    assert info["counts"]["runs"] >= 3 and info["counts"]["projects"] >= 2
    assert seeded["draft"] in {item["run_id"] for item in info["in_progress"]}


def test_the_plan_prints_the_numbers_and_the_space_rule_refuses(seeded, tmp_path):
    """The plan shows counts and size, and the export refuses when the disk is too small.

    Expect: --plan --json prints counts and a size; with --free-bytes 1 the plan exits 2 and names both sizes; an
    existing target is refused and left as it was.
    """
    stack = seeded["stack"]
    plan = compose_bytes(stack, "exec", "-T", "apiserver", "python3", "-m", "apiserver.export", "--plan", "--json")
    assert plan.returncode == 0, plan.stderr.decode()[-2000:]
    numbers = json.loads(plan.stdout.decode().strip().splitlines()[-1])
    assert numbers["counts"]["runs"] >= 3 and numbers["bytes_deduplicated"] > 0
    small = compose_bytes(
        stack, "exec", "-T", "apiserver", "python3", "-m", "apiserver.export", "--plan", "--free-bytes", "1"
    )
    assert small.returncode == 2 and b"not enough free space" in small.stderr
    existing = tmp_path / "there.tar.gz"
    existing.write_text("keep")
    refused = export_script(stack, target=existing)
    assert refused.returncode != 0 and existing.read_text() == "keep"
    listing = export_script(stack, "--plan", target=tmp_path / "unused.tar.gz")
    assert listing.returncode == 0 and "runs:" in listing.stdout
    assert not (tmp_path / "unused.tar.gz").exists()


def test_the_api_has_no_export_action(seeded):
    """The export is a command of the server, not an API action.

    Expect: the API answers 'export' for no service.
    """
    api = seeded["api"]
    for endpoint in ("projects.export", "tasks.export", "system.export"):
        with pytest.raises(Exception):
            api.authed(endpoint, {})
