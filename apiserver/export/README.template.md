# CairnML export: a readable copy of a server's work

This folder is a copy of the work stored on a CairnML server. CairnML is a server where people keep their machine
learning projects: runs, the numbers they measured, the files they produced, and the datasets they trained on.

You do not need CairnML to read this copy. Open the files in a file manager, or in any text editor. Each run, project
and dataset is a folder, and each file is a plain text file (YAML, CSV, JSON, Markdown) or a file of the kind it
was made from (for example an image).

**This is not a restore format.** You cannot put this copy back into a CairnML server. To restore a server, use the
server's own backup, described in the operations documentation of CairnML.

## How to unpack this archive

The archive is a single `.tar.gz` file. Unpack it with:

```
tar -xzf cairnml-export-<date>.tar.gz
```

This creates one folder, `cairnml-export-<date>`, with everything in it.

Some files in `.store/` are reached through links. The links are the way the same data is shared between places (see
below). On Linux and macOS, `tar` creates the links itself. On Windows, use a tool that creates symbolic links, for
example 7-Zip run as administrator, or WSL. Otherwise the files in `.store/` are still readable, but every link is
saved as a small plain text file that only holds the link's target.

## How to check that nothing was damaged

Open a terminal in the folder that holds `cairnml-export-<date>` and run:

```
cd cairnml-export-<date>
sha256sum -c SHA256SUMS
```

Every line should end with `OK`. The file `SHA256SUMS` lists the checksum of every regular file in this copy. A line
that says `FAILED` means that file changed after the export, or was not copied completely.

## The `.store/` folder: each piece of data is kept once

Many places in this copy can hold the same data. A dataset version and the run that used it can share the same file,
and ten versions of a dataset can share most of their files. To save space, every distinct file is kept once, in
`.store/`. Every other place is a relative link into `.store/`.

Every file in the store is one of the paths `.store/*`, and it is listed in `SHA256SUMS` like any other file.

The names in `.store/` say how each file was identified:

- `sha256-<hex>`: a file stored in CairnML (an artifact, a model, or a debug sample). The name is the SHA-256 checksum of
  the file.
- `md5-<hex>`: a file of a dataset. The name is the MD5 checksum that the dataset tool (DVC) records for it.

You do not need to follow the links to read the copy. A link opens the same file as the one in `.store/`.

## What is in each place

Every path below is relative to the folder `cairnml-export-<date>`. A `*` in a path stands for one name, which is the
name of a project, a run, a metric, and so on. Names are made safe for a file system: characters such as `/` are
replaced with `_`. If two names would be the same, the second one gets the id of its project or run added to it.

### `README.md`

This file. It is the first thing to read.

### `export.yaml`

Read this file to learn when and how the export was made. It holds:

- `format_version` and `server_version`: the version of this layout and of the CairnML server it was made from.
- `api_level`: the API level of the server.
- `started` and `ended`: the times of the export, in UTC.
- `counts`: how many projects, runs, users, repositories, models, artifacts, plots, metric series, log lines, datasets and
  dataset versions were exported, and `files`, the number of stored files linked into the archive (artifact, model,
  debug-sample and dataset files).
- `skipped`: every item that could not be exported, each with an `item` and a `reason`. For example, a file that was
  missing from object storage, or a dataset version that could not be read.
- `in_progress`: the runs that were still running when the export was made. Their files may be incomplete.

Items in `skipped` are not in the copy. Everything else is.

### `SHA256SUMS`

The checksum of every regular file in this copy, one file per line, in the form `<checksum>  <path>`. It is written last.
Check the copy with it, as described above.

### `users.yaml`

The users of the server: one entry per user, with `id`, `name`, `email` and `role` (and `given_name` and `family_name` when the user has a profile). Passwords, API keys and other
credentials are never in this file.

### `audit.jsonl`

The audit log of the server, one JSON object per line. Each line has the time (`ts`), who did it (`actor`), what was
done (`action`), the details (`detail`), the address it came from (`ip`) and the company. Values of details whose
names look like secrets (for example a token or a password) are replaced with `<redacted>`.

This file is in the copy only when the export was run with `--with-audit`. Without that option, the file is not there.

### `repositories.yaml`

The repositories the server knows: one entry per repository, with `id`, `host`, `path` (owner and name), `name`,
`reference`, `roles` (for example code or dataset), `owner` and `state`. It also lists the names of the credentials
the repository uses and what they point to. The credential secret is never written. Each entry lists the names of the
projects whose runs used the repository, and the commits that were used. Web addresses in this file never contain a
user name or a password.

### `projects/*/project.yaml`

One project: `id`, `name`, `basename`, `description`, `created`, `last_update`, `tags`, `system_tags`, `hidden` (true
when the project is hidden in the web app) and `parent`. Times are in UTC.

### `projects/*/runs/*/run.yaml`

One run, a single execution of a script. It holds:

- `id`, `name`, `display_name`, `project`, `type`, `status`, `status_reason`, `status_message`, `comment`, `tags`,
  `system_tags`, and `archived` (true for an archived run).
- `user`: the id and name of the person who started the run.
- `created`, `started`, `completed`, `last_update`: the times, in UTC.
- `queue` and `framework`.
- `script`: the program that was run. `binary`, `repository` (the web address, without any password), `repository_ref`
  (host, owner and name of the repository), `branch`, `tag`, `version_num` (the commit), `entry_point`, `working_dir`
  and `requirements`. The uncommitted changes are not here; see `uncommitted.patch`.
- `hyperparams`: the parameters of the run, grouped in sections.
- `configuration`: the configuration the run was given.
- `runtime` and `container`: details of the machine and container the run used.
- `models`: the models the run read (`input`) and wrote (`output`).
- `last_metrics`: the last value of each metric, per variant.
- `datasets`: the datasets the run used (see `datasets.yaml`).

Hyperparameters and configuration are the user's own data, and they are exported as they are. A person can put a secret
in them by mistake. Check them before you share this copy.

### `projects/*/runs/*/datasets.yaml`

The datasets the run used: one entry per dataset, with its `alias`, `kind`, `repo` (the web address, without any
password), `commit`, `content_hash`, `storage`, `id`, `reference` and `path`. The `path` is the folder of that
dataset version (see `datasets/`).

### `projects/*/runs/*/uncommitted.patch`

The changes in the code that were not yet committed when the run started. It is a text file in the usual `diff` format.
It is in the copy only when there were such changes.

### `projects/*/runs/*/console.log`

The console output of the run. One line per message, in time order, each with the time, the level and the message.

### `projects/*/runs/*/metrics/*/*.csv`

One series of a measured value, as a table. The folder is the name of the metric and the file name is the name of its
variant. There are two kinds of files:

- `<variant>.csv` (a scalar, for example a loss): the header is `iteration,value,timestamp`, one row per logged value.
- `<variant>.vector.csv` (several numbers at one step): the header is `iteration,index,value,timestamp`, one row per
  number, and `index` says which number of the vector it is.

The `timestamp` is the time as the server stored it, in milliseconds since 1970-01-01 UTC. You can open these files in
a spreadsheet program.

### `projects/*/runs/*/plots/*/*.json`

One plot the run logged, as the server stored it. The folder is the name of the metric and the file holds the plot
(its variant, and the iteration when the plot has one). The file is a JSON document that describes the figure.

### `projects/*/runs/*/debug-samples/*/*/*`

A debug sample the run logged, for example an image. The folders are the name of the metric and the variant. The file
name starts with the iteration. This is a link into `.store/`.

### `projects/*/runs/*/artifacts/*/*`

A file that the run produced as an artifact. The folder is the name of the artifact. This is a link into `.store/`.

### `projects/*/runs/*/artifacts/*/artifact.yaml`

The description of an artifact of the run: `name`, `key`, `type`, `mode`, `original_address` (where the file was
stored), and `exported`. When `exported` is `true`, the file is in the folder, with its `size`, `sha256` and
`content_type`. When `exported` is `false`, the file is not in the copy, and `reason` says why. A file that was stored
outside CairnML, for example in another bucket, is never copied. Its address is kept, so that it can be found.

### `projects/*/runs/*/models/*/*`

A model file that the run produced. The folder is the name of the model. This is a link into `.store/`.

### `projects/*/runs/*/models/*/model.yaml`

The description of a model the run produced: `name`, `id`, `framework`, `comment`, `tags`, `design`, `created`,
`original_address`, and `exported`. As for artifacts, `exported: false` means that the file is not in the copy, and
`reason` says why.

### `projects/*/models/*/*`

A model file of the project that no run in this copy produced. The folder is the name of the model and its id.
This is a link into `.store/`.

### `projects/*/models/*/model.yaml`

The description of such a model. Its fields are the same as those of `model.yaml` of a run.

### `projects/*/reports/*.md`

The text of a report task, in Markdown. The file name is the name of the task and its id.

### `datasets/*/dataset-info.yaml`

One dataset: `name`, `reference`, `storage` (where the data lives: `s3` for files in object storage, or `lfs` for a
dataset kept by Git LFS) and `repository` (`url`, `host`, `owner` and `repo`). No credential is written here.

### `datasets/*/versions/*/version.yaml`

One version of a dataset, which is one commit of its repository. It holds `commit`, `hash` (the checksum that the
dataset tool recorded for the version), and `runs` (the runs that used this version). When the server could read them,
it also holds `date`, `message`, `samples` and `splits`.

### `datasets/*/versions/*/data/**`

The files of one version of a dataset, in their folders, as the dataset tool stored them. Each file is a link into
`.store/`. Two versions that share a file point to the same object in `.store/`. A dataset kept with `lfs` has no files
here, only the two YAML files above.

## What is not in this copy

- **Secrets.** Passwords, API keys, access tokens, the secrets of Git credentials, and private keys of devices are never
  exported. The names of credentials are kept, so that you can see which repository used which credential, but not
  their values.
- **Git history.** Git repositories are not copied. Only the reference to each one is kept (host, owner, repository
  and commit).
- **Audit log.** It is in the copy only when the export was run with `--with-audit`.
- **Restore.** This copy cannot restore a server. Use the server's own backup for that.
- **Data kept outside CairnML.** A file that is stored outside CairnML is not copied. Its address is written in its
  `artifact.yaml` or `model.yaml`, with `exported: false`.
- **Git-LFS datasets.** Only their description and their versions are kept, not the data.

## How long an export takes

Measured on one machine, with the export running on the live server: 150 runs with 300,000 scalar points and 30,000 log
lines, and 600 stored files that are 450 distinct ones (470 MiB; 3.4 GB if every copy were kept), took about 22
seconds, including the plan. The time grows with the number of events and the size of the files; the web app and the
API stay available while it runs.
