# End-to-end tests: the catalogue

Every test of the suite in `tests/e2e/`, module by module, with what it checks. How the suite works, what it needs and how to
run it is in [E2E.md](E2E.md). The one known defect (the access policy) is described there, with its issue.

A test that names a defect fails because of that defect; no test is marked as expected to fail.
**Skip**: skipped with the reason shown in the report.

Run one module with `pytest tests/e2e/<file>`, one test with `pytest tests/e2e -k <name>`.

**Last full run:** see "Status of the last full run" in [E2E.md](E2E.md).

## test_00_isolation.py: the suite runs on its own stack

| Test | Checks |
|---|---|
| `test_the_addresses_are_not_the_ones_of_the_deploy_stack` | The API, web, sign-in and storage addresses are not the ports or host names of the stack under `deploy/`. |
| `test_the_api_is_served_by_this_suites_compose_project` | The API answering is a container of this session's compose project, on the published port. |

## test_02_enrolment.py: enrolling a machine

Section 1 of E2E.md. Every enrolment goes through `cairnml init` and the real sign-in page.

| Test | Checks |
|---|---|
| `test_init_enrols_the_machine_and_writes_its_key` | The device key is written with mode 0600; the configuration names the device and the server. |
| `test_whoami_names_the_admin_and_the_device` | `cairnml whoami` prints the signed-in user and the device id. |
| `test_whoami_uses_the_device_key_without_a_browser` | `cairnml whoami` never opens a sign-in page (the browser command is set to fail). |
| `test_init_again_without_force_is_refused` | An enrolled machine refuses a second `cairnml init`; the key is unchanged. |
| `test_init_with_force_revokes_the_old_device` | `--force` revokes the previous device; its old key gets no token, the new key does. |
| `test_logout_revokes_the_device_and_removes_its_key` | `cairnml logout` revokes the device on the server and removes the key. |
| `test_whoami_after_logout_says_not_enrolled` | After logout, `cairnml whoami` says the machine is not enrolled. |
| `test_logout_on_a_machine_that_is_not_enrolled_does_nothing` | Logout on an unenrolled machine exits cleanly and says so. |
| `test_init_with_an_unreachable_server_writes_nothing` | An unreachable server is reported as such, and no key is written. |
| `test_init_takes_the_servers_address_and_finds_the_api` | The server is given as one address, without the path; the API address (`/cairnml/api` of it) is worked out. |
| `test_member_enrols_as_a_plain_user` | A plain user enrols; `whoami` shows the user, not the admin role. |

## test_03_device_security.py: what the server refuses

Section 1, the trust side of enrolment. Each request is built with the REST client, to be wrong in one way.

| Test | Checks |
|---|---|
| `test_assertion_signed_with_another_key_is_refused` | An assertion signed with another key gets no token. |
| `test_assertion_for_another_server_is_refused` | An assertion addressed to another server gets no token. |
| `test_expired_assertion_is_refused` | An expired assertion gets no token. |
| `test_assertion_cannot_be_used_twice` | A replayed assertion gets no second token. |
| `test_token_of_a_device_is_refused_once_the_user_is_disabled` | A disabled account's device is refused within the directory sync interval (60 s). The test polls for up to 150 s. |

## test_04_tracking.py: metrics, parameters, console, debug samples

Section 3 of E2E.md. A training script records a run on the client; every check reads the run back in another process.

| Test | Checks |
|---|---|
| `test_scalars_keep_every_point_of_both_series` | 100 points each for `loss/train` and `loss/val`. |
| `test_scalars_keep_the_iteration_of_each_point` | Iterations run from 0 to 99. |
| `test_scalar_values_are_the_ones_reported` | First and last values equal what the script reported. |
| `test_parameters_are_stored_in_the_configuration` | `General/epochs` and `General/lr` are in the run's configuration. |
| `test_set_parameters_replaces_the_whole_set_and_set_parameter_adds` | A group write replaces the parameters; a single write adds one (the SDK's documented behaviour). |
| `test_single_value_appears_in_the_summary` | The single value `accuracy` is in the summary. |
| `test_console_line_is_stored` | The console line printed by the script is stored. |
| `test_debug_image_is_stored` | The debug image is stored as a debug sample. |
| `test_run_is_completed_after_it_closes` | Status is `completed` after `task.close()`. |
| `test_run_is_listed_under_its_project` | The run is listed under the project, by name. |
| `test_two_runs_of_one_name_are_two_experiments` | Two runs with one name are two different experiments. |
| `test_run_without_a_project_name_goes_to_the_default_project` | An empty project name is accepted; the run is filed under a project. The run is deleted at the end. |

## test_05_artifacts.py: artifacts of every kind

Section 2 of E2E.md. One task uploads every kind of artifact; each check reads it back in a new process.

| Test | Checks |
|---|---|
| `test_artifact_content_matches_after_read_back[file, folder, dict, frame, array, image, pickled, with_metadata]` | Each kind comes back with the same content as uploaded (the folder as a zip, extracted and compared file by file). |
| `test_artifact_content_matches_after_read_back[kind]` | For each kind (file, folder, dict, frame, array, image, pickled, with_metadata): the content read back on another process equals the content uploaded. |
| `test_every_uploaded_artifact_is_listed_on_the_task` | All uploaded names are listed on the task. |
| `test_file_artifact_records_its_sha256` | The recorded hash is the sha256 of the uploaded bytes. |
| `test_metadata_is_stored_and_returned` | `metadata={...}` is returned with the artifact. |
| `test_artifacts_without_metadata_have_none` | An artifact without metadata has none. |
| `test_large_file_uploads_and_downloads_intact` (slow) | A 20 MB file, above the 8 MB multipart threshold, comes back intact. |
| `test_download_link_serves_the_stored_bytes_from_object_storage` | `datachunks.prepare_download` gives a link on the storage service; the bytes behind it have the uploaded sha256. |
| `test_a_member_who_is_not_the_owner_cannot_delete_the_run` | Fails on defect: a plain user may delete another user's run; 403 is expected (cairnml-server #3). |
| `test_a_downloaded_artifact_is_identical_on_a_second_download` | Two downloads give the same bytes and the same recorded hash. |

## test_06_git.py: git-managed and unmanaged code

Section 4 of E2E.md. The repositories are local (a bare remote and a checkout); the two GitHub tests need GitHub and the GitHub App (E2E.md, "GitHub tests"), and only read; the App is assigned to the repository it reads (credentials are used only when assigned).

| Test | Checks |
|---|---|
| `test_run_from_a_checkout_records_repository_branch_and_commit` | The run records the remote, the branch `main`, and the commit; the script sees the same commit. |
| `test_uncommitted_changes_are_recorded_as_a_diff` | An uncommitted change is recorded as the diff; the commit stays the last one. |
| `test_script_outside_git_is_recorded_without_a_repository` | A script outside git has no repository recorded, and its code is kept with the run. |
| `test_checkout_without_a_remote_records_commit_but_no_url` | A checkout with no remote records its commit and no URL. |
| `test_job_clones_the_recorded_commit_and_reports_it` | A job clones the recorded commit and reports it. |
| `test_repository_on_github_is_refused_at_enqueue_without_an_assigned_credential` | Enqueueing a private github.com repository with no credential assigned queues nothing and leaves the task Failed, with the reason "access refused" and a message that names GitHub. |
| `test_a_repository_the_app_cannot_read_is_refused` | **Skip** unless `CAIRNML_E2E_GITHUB_REPO` is set. A job whose repository the assigned App cannot read (`CAIRNML_E2E_GITHUB_PRIVATE_REPO`, or a name that does not exist under the test repository's owner) is Failed with a message, and no token is in the message. |
| `test_a_client_device_cannot_get_a_repository_token` | **Skip** unless `CAIRNML_E2E_GITHUB_REPO` is set. A person's machine gets no repository token for a repository the App can read. |

## test_07_datasets_models.py: datasets and models

Section 7 of E2E.md. Each step runs in its own process. The six dataset tests publish to the test repository on GitHub (a branch under `e2e/`, removed afterwards) and are skipped unless `CAIRNML_E2E_GITHUB_REPO` is set; the model tests need no GitHub.

| Test | Checks |
|---|---|
| `test_dataset_keys_for_an_enterprise_address_reach_its_own_prefix_and_no_other` | Needs no GitHub. The keys for an enterprise address write and read under the prefix with the host in it, in the real object store, and are refused under the github.com prefix and the old prefix of the same owner and name; the keys for a github.com address reach both of its prefixes. |
| `test_dataset_is_published_in_two_versions` | A native dataset is published twice to a branch of the test repository; the second commit lacks the image that was removed. |
| `test_second_machine_gets_the_same_files_and_hashes` | `Dataset.get` in another process gives the same files with the same hashes, for both commits. |
| `test_an_older_version_keeps_its_deleted_file` | The first commit still has the file the second one removed. |
| `test_a_run_records_the_dataset_it_used` | The run has the repository, commit and content hash under `Datasets/<alias>`. |
| `test_a_commit_that_was_not_pushed_is_refused` | A commit that exists only on the author's machine cannot be fetched. |
| `test_dataset_fetch_of_an_unknown_commit_fails` | An unknown commit fails. |
| `test_model_is_listed_under_its_run` | The model is listed in the run's output models. |
| `test_model_downloads_intact_on_another_machine` | The model's weights come back with the same digest. |

## test_08_agents.py: enrolling and running an agent

Section 5 of E2E.md. The agent is the daemon on its own queue (the one made at its enrolment), in its own home, with its own device key and worker name.

| Test | Checks |
|---|---|
| `test_admin_enrols_the_agent_machine_with_its_own_key` | `cairnml-agent init` (as admin) writes an agent key with mode 0600 and a device id. |
| `test_agent_device_is_kind_agent` | The device is listed as kind `agent`, not revoked. |
| `test_member_can_enrol_an_agent` | A plain user enrols an agent; an agent key and a device id are written. |
| `test_agent_registers_as_a_worker_listening_to_its_queue` | The worker is in the server's worker list, and its queues include the agent's own queue. |
| `test_agent_without_its_key_does_not_register` | An agent whose key is removed never registers, and its log names the key. |
| `test_agent_without_its_key_says_to_enrol_it` | The log says to run `cairnml-agent init`, not a raw `Errno 2`. |

## test_09_jobs.py: queue and execution

Section 6 of E2E.md. A job waits in the agent's queue until the agent takes it.

| Test | Checks |
|---|---|
| `test_enqueueing_a_queued_task_again_leaves_it_queued_once` | Enqueueing a queued task again is accepted and leaves it queued, once. |
| `test_enqueue_works_after_the_task_was_read` | Enqueue after a service call is refused ("upgrade cairnml-server"). |
| `test_job_with_a_missing_image_fails_once_and_is_not_rescheduled` | An image that cannot be pulled ends the job `failed`, with no retry: only lost attempts are retried. |
| `test_job_runs_to_completion_with_its_scalars_and_artifact` | The job completes, with its scalars and its artifact. |
| `test_failing_job_is_failed_with_its_traceback_and_the_agent_is_free` | A job raising after two scalars ends `failed`, with the traceback in its log. |
| `test_aborted_job_stops_within_thirty_seconds` | A job whose body has started is aborted, and stops within 30 s. |
| `test_agent_reports_no_running_job_once_a_job_completes` | After a job completes, the agent reports no running job. |

Not yet covered (E2E.md, section 6): live usage of a running job, resource limits inside the container, and the job's
working folder removed afterwards. Lost-worker detection (a stopped agent is dropped after the server's 600 s worker
timeout) is not covered either.

## test_10_web_app.py: the web app as a person sees it

UI checks of E2E.md, in headless Chromium. Each test signs in through the real sign-in form, in a fresh context.

| Test | Checks |
|---|---|
| `test_sign_in_renders_the_dashboard` | Sign-in lands on the dashboard, with recent projects, recent experiments and "Manage workers and queues". |
| `test_manage_workers_and_queues_page_opens` | "Manage workers and queues" opens the page with the WORKERS and QUEUES tabs. |
| `test_recent_experiments_list_a_run_recorded_from_the_client` | A run recorded from the client appears under recent experiments. |
| `test_stale_cookie_goes_to_the_sign_in_page` | A stale session cookie sends the browser to sign-in; no half-loaded page. |
| `test_dark_mode_renders_with_a_dark_background` | In dark mode the painted background is dark. |
| `test_light_mode_renders_with_a_light_background` | In light mode the painted background is light. |
| `test_dashboard_has_no_horizontal_scroll_at_phone_width` | At 390 px wide the dashboard does not scroll sideways. |
| `test_restarting_the_api_keeps_the_dashboard_rendering` (`test_13_api_restart.py`) | Restart regression: after the API container restarts, a reload renders the same dashboard. Runs last, in its own module. |

## test_11_cleanup.py: deleting what the suite made

Section 8 of E2E.md. The stack itself is removed at the end of the session (`conftest.py`).

| Test | Checks |
|---|---|
| `test_deleted_run_loses_its_stored_bytes` | After a run is deleted, the asynchronous delete service removes its artifact from object storage (the link stops serving the bytes). |
| `test_datachunk_route_refuses_a_deleted_run` | Asking for a download link of a deleted run is refused. |

## test_12_web_runs.py: runs in the web app

The scalars chart, console, debug samples, comparison, dashboards and live job status.

| Test | Checks |
|---|---|
| `test_scalars_page_draws_both_series_of_the_loss` | The legend names `train` and `val`; the summary shows `accuracy 0.93`; the chart is drawn. |
| `test_hovering_the_chart_shows_a_tooltip` | Moving the pointer over the plot changes what is drawn (the tooltip and guide line). The tooltip values are drawn on a canvas, so the stored values are checked through the API in `test_04` instead. |
| `test_console_tab_shows_the_line_the_script_printed` | The console tab shows the line the script printed. |
| `test_debug_sample_renders_as_an_image` | The debug sample is an image that renders (natural width above zero). |
| `test_comparison_view_overlays_both_runs` | The project's scalars view lists both runs and draws `loss` across them. The view is opened by clicking the scalars button of the experiments toolbar (by position, as the toolbar has no text). |
| `test_project_tabs_offer_tasks_and_experiments` | The project header shows the TASKS and EXPERIMENTS tabs. |
| `test_task_folder_lists_its_experiments` | The project's TASKS tab lists the run's task. |
| `test_single_click_selects_and_double_click_opens_a_project` | A single click on a project does not navigate; a double click opens the project. |
| `test_workers_page_shows_a_running_job_without_a_reload` | The worker that runs a job shows the job on the Workers page, without a reload of the page. |

## test_14_job_token_renewal.py: a long job keeps its token

| Test | Checks |
|---|---|
| `test_a_job_longer_than_its_token_lifetime_completes_and_its_token_is_renewed` | A job that runs past its first token's expiry completes with its result artifact, and the agent's log records a renewal for the task. |

## test_15_export.py: the export of the whole server as a human-readable archive

One setup records real runs through the SDK (metrics, a series longer than one page of events, text lines, a plot, a debug
image, artifacts, a model), adds what the SDK cannot (vector events, a dataset in the dataset bucket, an artifact whose
stored object is gone, a draft with a diff, an archived run), runs `deploy/scripts/export.sh` against the stack, unpacks the
archive with `tar` and checks it with plain tools only.

| Test | Checks |
|---|---|
| `test_one_file_with_one_top_folder_and_the_required_files` | The export writes one file, with one top folder holding README.md, export.yaml and SHA256SUMS. The archive unpacks to exactly one folder named `cairnml-export-<UTC time>`, with the three files. |
| `test_every_checksum_verifies_and_every_link_stays_inside` | The archive can be checked with plain tools. `sha256sum -c SHA256SUMS` passes for every regular file, and every symbolic link resolves to a file inside the folder. |
| `test_the_exported_server_is_unchanged_and_stayed_available` | The export only reads. The number of documents of every collection and of events is the same before and after, and the API answered every request issued while the export ran. |
| `test_each_project_and_run_has_its_document_equal_to_the_api` | Projects and runs are exported with the values the API reports. `project.yaml` and run.yaml of the recorded run equal the API's name, status, project, tags and parameters; the two projects whose names collide after the safe name have two folders; the archived run is there and marked archived. |
| `test_the_uncommitted_diff_is_exported_and_the_password_is_not` | The uncommitted diff is exported as a patch; the repository URL loses its password. `uncommitted.patch` equals the diff; a run created without a diff has none; run.yaml names host, owner and repo. |
| `test_scalar_series_are_csv_files_and_a_long_series_is_complete` | Scalars are one CSV per series. Loss/train.csv and loss/val.csv have 5 rows; a series of 1200 iterations has 1200 rows in order (more than one page of events, so a paging fault shows); the headers are exact. |
| `test_vector_events_are_exported_with_an_index_column` | Vector events are one CSV with one row per element. Two events of three elements give a header and six rows. |
| `test_console_log_holds_the_text_lines_in_order` | The console output is one text file. The three reported lines are in console.log, in the order reported. |
| `test_a_plot_is_exported_as_json` | A plot is a JSON file Plotly can read. Plots/roc/a_0.json parses as JSON and holds the reported points. |
| `test_artifacts_models_and_debug_samples_are_real_files_with_the_stored_bytes` | Stored files are real files, kept once in the content store. The kept artifact, the model weights and the debug sample are links into .store whose content hashes equal what was uploaded; an artifact stored outside CairnML has only its address, marked not exported. |
| `test_a_missing_object_is_skipped_with_its_reason_and_the_export_goes_on` | An object that is gone from the storage does not stop the export. No link for it, one entry in export.yaml's skipped list with a reason, the exit code was 0, and the other artifact of the same run is there. |
| `test_dataset_versions_are_plain_files_stored_once` | Dataset versions are real file trees, and equal content is on disk once. Both versions have their files as links; .store holds the 4 distinct objects of the two versions (alpha, beta, gamma, delta); a hash read from a run's record resolves. |
| `test_the_repository_is_a_reference_and_no_git_data_is_in_the_archive` | Git data is referenced, not copied. Repositories.yaml lists the dataset repository by host, owner and repo; there is no .git folder and no manifest, adapter or dataset file of the repository. |
| `test_no_secret_of_the_stack_is_in_the_archive` | The archive holds no secret. None of the stack's secret files, its admin and storage passwords, nor the password in a repository URL occur in any file of the unpacked folder or in the archive file itself (searched as plain bytes). |
| `test_users_are_always_exported_and_the_audit_log_only_when_asked` | users.yaml is always there; audit.jsonl only with --with-audit. `users.yaml` lists the admin with id, name, email and role and nothing secret; without the flag there is no audit.jsonl; with the flag there is one and it is valid JSON lines. |
| `test_export_yaml_reports_the_run` | export.yaml states what was exported. Format_version, server_version, api_level, started and ended (UTC), counts equal to the data, and the run that is still a draft in the in-progress list. |
| `test_the_plan_prints_the_numbers_and_the_space_rule_refuses` | The plan shows counts and size, and the export refuses when the disk is too small. --plan --json prints counts and a size; with --free-bytes 1 the plan exits 2 and names both sizes; an existing target is refused and left as it was. |
| `test_the_api_has_no_export_action` | The export is a command of the server, not an API action. The API answers 'export' for no service. |

## test_queue_ownership.py: who owns, uses and sees a queue

Queue ownership through the REST API as enrolled plain users, with the admin for the admin rules. A queue the caller may
not use is reported as missing (400 `Invalid queue id`); a refusal to manage it is 403.

| Test | Checks |
|---|---|
| `test_a_non_admin_creates_a_queue_and_it_is_recorded_as_theirs` | A plain user's queue records the user as `created_by`. |
| `test_the_owner_updates_the_queue` | The owner renames its queue. |
| `test_the_owner_sets_its_queue_public` | The owner sets the public flag. |
| `test_the_owner_adds_and_removes_a_grant` | The owner grants the queue to a user and removes the grant. |
| `test_the_owner_sets_the_metadata_of_its_queue` | The owner adds metadata to its queue. |
| `test_a_grantee_enqueues_a_task_in_the_queue` | A grantee enqueues its own task. |
| `test_a_grantee_cannot_update_or_delete_the_queue` | A grantee's update and delete are refused (403). |
| `test_a_grantee_cannot_add_a_grant_or_set_metadata` | A grantee's grant and metadata changes are refused (403). |
| `test_a_grantee_cannot_set_the_queue_public` | A grantee cannot set the public flag (403). |
| `test_a_project_member_sees_only_the_allocated_projects_they_belong_to` | `queues.get_projects` lists only the allocated root projects the member is in. |
| `test_an_outsider_cannot_see_or_use_the_queue` | An outsider cannot read, list, or enqueue into the queue. |
| `test_an_admin_sees_every_queue_and_every_allocated_project` | The admin lists the queue and every root project it is allocated to. |
| `test_a_grantee_dequeue_is_refused_once_the_grant_is_removed` | After its grant is removed, the grantee cannot dequeue its task, which stays queued. |
| `test_the_owner_dequeues_its_own_task_while_it_can_use_the_queue` | The owner dequeues its own task. |
| `test_a_worker_for_a_queue_the_user_neither_owns_nor_holds_is_refused` | Registering a worker for a private queue of someone else is refused (400). |
| `test_a_worker_for_a_public_queue_is_accepted` | Registering a worker for a public queue is accepted. |

## test_users_delete.py: deleting a user

`users.delete` is internal (the roles system and root only). The suite signs a system-identity token itself, from the admin
device's valid token and the stack's token secret.

| Test | Checks |
|---|---|
| `test_the_device_of_a_deleted_user_is_refused` | After `users.delete`, the token the user's device held is refused (401 or 403), and so is a new exchange of the device's key. Guards #320 and #321 together: the end of a deleted user's device access through the real call path; the deletion of the sign-in record is proven by the unit tests. |

## Status of the last full run

The status of the last full run, the open results and the known defects are in [E2E.md](E2E.md). The status is kept there
so the catalogue does not repeat it.
