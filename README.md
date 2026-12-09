<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/cairnml-logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/cairnml-logo.svg">
    <img src="assets/cairnml-logo.svg" alt="CairnML" width="480">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/gianlucapargaetzi/cairnml-server/actions/workflows/ci.yml"><img src="https://github.com/gianlucapargaetzi/cairnml-server/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/gianlucapargaetzi/cairnml-server/releases"><img src="https://img.shields.io/github/v/release/gianlucapargaetzi/cairnml-server?style=flat-square&color=blue" alt="Release"></a>
  <a href="https://hub.docker.com/r/gianlucapargaetzi/cairnml-server"><img src="https://img.shields.io/docker/v/gianlucapargaetzi/cairnml-server?style=flat-square&logo=docker&logoColor=white&sort=semver&label=docker%20image" alt="Docker image"></a>
  <a href="https://hub.docker.com/r/gianlucapargaetzi/cairnml-server"><img src="https://img.shields.io/docker/pulls/gianlucapargaetzi/cairnml-server?style=flat-square&logo=docker&logoColor=white&label=docker%20pulls" alt="Docker pulls"></a>
  <a href="https://github.com/gianlucapargaetzi/cairnml-server/stargazers"><img src="https://img.shields.io/github/stars/gianlucapargaetzi/cairnml-server?style=flat-square&logo=github" alt="GitHub stars"></a>
  <a href="https://github.com/gianlucapargaetzi/cairnml-server/blob/main/LICENSE"><img src="https://img.shields.io/github/license/gianlucapargaetzi/cairnml-server?style=flat-square&color=green" alt="License"></a>
</p>

# CairnML Server

CairnML Server is the self-hosted part of CairnML. One script starts everything it needs in Docker: the sign-in service, the API, the web app and object storage. The SDK and the agents connect to it, and every run is recorded on it.

## Features

- Task tracking, with tasks stored with their parameters, metrics and artifacts.
- Job queues for agents on other machines.
- Object storage for artifacts, models and datasets.
- Sign-in through Keycloak, with one key per machine instead of shared access keys.
- The web app, served from the same host.
- One setup script that detects the server's address and generates its secrets.

## Prerequisites

- Linux
- Docker Engine with Docker Compose v2.20 or newer
- `git`, `openssl`, `python3` and `curl`
- A host that other machines can reach over the network

## Installation

**1. Clone the repository**

```bash
git clone https://github.com/gianlucapargaetzi/cairnml-server.git
cd cairnml-server
```

**2. Start the server**

```bash
deploy/scripts/bootstrap.sh
```

The first run builds the images and takes a while. The script generates the passwords and keys the stack needs and keeps them outside the repository, in `~/.local/share/cairnml`. It is safe to run again, for example after an update. An install from before the Git credentials feature needs one run after the upgrade: it creates the missing `git_credentials_key` secret and removes no data (see [Operate the server](docs/operations/operate.md#upgrade)). It does not stop the stack (one exception: an install from before the stack's network had a fixed subnet is stopped once with `docker compose down`, no `-v`, and started again): it rebuilds the images and recreates the containers whose image or configuration changed, which can include the server containers on a run that changes nothing, so those services are down while they restart. Data and secrets are kept. See [Operate the server](docs/operations/operate.md).

## First sign-in

1. Open `http://<server-ip>/cairnml/`.
2. Sign in as the user named in `KC_ADMIN` (`cairnadmin` by default), with the password `CAIRNML_ADMIN_PASSWORD` in `deploy/.env`.

Your account is created at the first sign-in.

## Users and admins

Accounts are kept in Keycloak, in the `cairnml` realm. Self-registration is off, so an administrator creates every account. A user is a CairnML admin while they hold the `cairnml-admin` realm role. The server picks up changes to accounts and roles within about a minute.

The server runs over plain HTTP, so use it on a network you trust. See [Network and security](#network-and-security).

### The admin account

Setup creates the admin named `KC_ADMIN` in `deploy/.env` (`cairnadmin` by default). It is the Keycloak administrator in the `master` realm, with the password `KC_ADMIN_PASSWORD`, and the CairnML admin in the `cairnml` realm, with the password `CAIRNML_ADMIN_PASSWORD`. The two passwords are generated separately, so a leak of one does not open the other. Keycloak also creates a temporary admin, `kcadmin`, on its first start. Setup deletes it from both realms once `KC_ADMIN` has signed in, so no temporary account is left behind.

To change the Keycloak administrator's password, set `KC_ADMIN_PASSWORD` in `deploy/.env` and run `deploy/scripts/bootstrap.sh` again. When the password has changed, setup asks in the terminal for the previous one. It is not stored. To change the CairnML sign-in password of the admin, set `CAIRNML_ADMIN_PASSWORD` and run the setup again: it needs no previous password.

### Add users

1. Open the Keycloak admin console at `http://<server-ip>/cairnml/idp/admin` and sign in as `KC_ADMIN`.
2. Choose the `cairnml` realm in the realm selector at the top left.
3. Go to **Users**, then **Add user**. Enter a username, email and name, and turn on **Email verified**.
4. On the new user's **Credentials** tab, set a password and leave **Temporary** off.

A plain user can sign in and use the server, but cannot do admin tasks. Their CairnML account is created the first time they sign in.

### Make someone admin, or remove the role

On the user's **Role mapping** tab, click **Assign role**, choose **Filter by realm roles** and assign `cairnml-admin`. To remove the role, unassign it on the same tab.

### Disable or remove a user

Switch the user's **Enabled** off in the `cairnml` realm. Their new sign-ins are refused, and the devices they own stop working. Disabling can be undone; deleting removes the account from Keycloak.

## GitHub App

Remote execution checks the repository of every job before it is queued. A credential is used only when it is assigned to the repository: the server has no company or host fallback. A public repository, on any host, needs none and is cloned without a token; an assigned credential is used if there is one, and if it fails on a public repository the repository is read without it and its row shows a warning. A private repository is read only with a credential assigned to it (by the project's owner, or by the person who runs the job inside a project whose owner has none, with a warning), and the job is refused, with the reason, when there is none. A GitHub App is the credential for `github.com` and for GitHub Enterprise servers; a Git token is the credential for other hosts (see [Git credentials for other hosts](#git-credentials-for-other-hosts)).

An App is created once and installed on every repository that jobs will run from; step 1 says which accounts can hold an installation. An admin can add it as a company App in the web app, so that every user can assign it to their own repositories; a user can also add one of their own. Adding it assigns it to nothing: assign it to a repository, from the repository's **Credentials** table or when adding it. Nothing is set in `deploy/.env`.

**1. Create the App.** On GitHub, open **Settings → Developer settings → GitHub Apps → New GitHub App** (for an organisation, the same page under the organisation's settings). Fill in:

- **GitHub App name:** any name, for example `cairnml-<your-name>`.
- **Homepage URL:** the server's web address, for example `http://<server-ip>/cairnml/`.
- **Webhook:** untick **Active**. CairnML does not use webhooks.
- **Repository permissions:** set **Contents** to **Read and write** and **Workflows** to **Read and write**. Leave every other permission at **No access**. Jobs and agents only ever get a read-only token for their repository; the write access is for a person who publishes a dataset (`cairnml dataset push`), whose token the server issues with `contents: write` and `workflows: write`, and GitHub refuses a token with more access than the App has. If nobody publishes datasets, **Contents: Read-only** is enough. See [Repositories and datasets](#repositories-and-datasets).
- **Where can this GitHub App be installed?** choose **Only on this account**, unless other accounts must use it.

Click **Create GitHub App**. Note the **App ID** shown at the top of the App's page.

**2. Create a private key.** On the App's page, under **Private keys**, click **Generate a private key**. GitHub downloads a `.pem` file.

**3. Install the App on your repositories.** On the App's page, open **Install App**, choose the account, and select **Only select repositories**. Pick every repository that jobs will run from. A repository that is not selected is refused when a job is queued.

**4. Give the App to the server.** In the web app, open **Settings → Access**, and click **Set company GitHub App** (an admin; a company App is offered to every user) or add one of your own. Enter the **App ID**, leave **API address** empty for github.com, and upload the `.pem` file from step 2. The server checks the key with GitHub before it saves anything, and then keeps the ID and the key encrypted in its database. Nothing about the App is read from `deploy/.env`, and the key is never shown again.

**5. Assign it to the repository.** Open the repository's **Credentials** table and choose the App. To check the setup, commit and push a change to a repository the App is installed on, and enqueue a job from it: a job whose repository is read with an App runs only from a commit that the host has. The Settings → Access page shows the App's state, and **Check** runs the check again. A refused job names the step that is missing: when no credential is assigned, the message says to assign one; when the App is not installed on the repository, it is `the GitHub App is not installed on <owner>/<repo>`. The messages on `github.com` link to this section. The other refusals are listed in [Troubleshooting](docs/operations/troubleshooting.md).

**A GitHub Enterprise server.** Add a GitHub App with the **API address** of an enterprise server (for example `https://github.example.org/api/v3`) in **Settings → Access**, and assign it to a repository on that server from the repository's **Credentials** table or when adding it. The commit of a job is checked with that App's own API address. The credential lists never filter by host or kind: any credential you may use can be assigned to any repository, and when it cannot read it, the repository's row shows the host's reason (for example that the App is not installed on it), the same way a manual check does.

### Git credentials for other hosts

A private repository on a Git host other than GitHub (for example GitLab) is read with a Git token that is assigned to it. A public one needs none: the server asks the host, without credentials, whether it serves the repository. Nothing is matched by host: a token that nobody assigned reads nothing.

An admin creates the token once, as a company credential, with the `git_credentials.set` call of the API, version 2.41, with a JSON body such as `{"host": "gitlab.example.com", "path": "team/", "username": "<user>", "secret": "<access token>"}`. `host` and `path` only label what the token is for; they do not choose which repository it reads. The secret is encrypted at rest and is never returned. Every user then finds the token in the credential lists (Settings → Access and the repository's **Credentials** table) and assigns it to their own repositories. `git_credentials.delete` removes it, and `git_credentials.get_all` lists the labels, without secrets. The agent gets the token when it fetches a repository the token is assigned to. The web app and the SDK have no screen or command for creating the token yet.

## Network and security

The first release is for a local network (LAN). It has these limits, and they are the intended behaviour, not bugs:

- **Plain HTTP only.** The stack does not offer TLS: there is no certificate setup and no supported way to put HTTPS in front of it. Sign-in cookies, access tokens and object-storage links travel unencrypted. Use the server only on a network you trust, and do not publish its ports to the internet. The proxy sends no `Strict-Transport-Security` header, because browsers ignore it over plain HTTP.
- **Sign-in service in development mode, with an embedded database.** Keycloak runs with `start-dev` and stores its users and realm in an embedded H2 database, in `data/idp` under `CAIRNML_HOME`. This is the setup for LAN installs. Back up the folder with the stack stopped (see [Operate the server](docs/operations/operate.md#backup)).
- **The Keycloak admin console is on the same address.** It is served at `/cairnml/idp/admin`, so every machine that can reach the web app's port can open it, and sign-in there needs the admin's password. Use the machine's firewall to keep the port to the machines that need it.

Keep `CAIRNML_COOKIE_SECURE` at `false` and `CAIRNML_PUBLIC_ORIGIN` empty unless you know what they do. The first release does not require them.

## Connect the clients

The server needs no address of its own: it answers to any address of this machine (`localhost`, its IP address or its host name), and names itself after the address the client used. Everything is under `/cairnml` of that address, so the root of the machine stays free for other sites:

| What | Address |
|---|---|
| Web app | `http://<server-ip>/cairnml/` |
| API | `http://<server-ip>/cairnml/api` |
| Sign-in service (Keycloak) | `http://<server-ip>/cairnml/idp/` |

The clients take the address of the server and work out the rest:

- **SDK:** `cairnml init http://<server-ip>`, see the [SDK](https://github.com/gianlucapargaetzi/cairnml).
- **Agents:** any signed-in user enrols an agent with `cairnml-agent init http://<server-ip>`, installed with `pip install "cairnml[agent]"`; see the [SDK](https://github.com/gianlucapargaetzi/cairnml).

Opening `http://<server-ip>/` leads to the web app. Nothing else is served at the root.

### Machines without a browser

On a machine with no browser, such as a headless server, a remote shell or a container, `cairnml init` and `cairnml-agent init` show a short code and an address. Open the address on any device, sign in, and enter the code. Add `--device` to use this sign-in on any machine. On Linux without a graphical session it is used automatically.

The device sign-in is on for the `cairnml-sdk` client. Existing installs get it by running `deploy/scripts/bootstrap.sh` again, which applies the CairnML clients from `deploy/idp/realm-cairnml.json`. No change in the admin console is needed.

### Ports

The stack publishes three ports on the machine. They are the defaults, and each can be changed in `deploy/.env` when something else already uses it. The server follows: the proxy listens on the new port, and the addresses the server gives to clients name it.

| Setting in `deploy/.env` | What | Default |
|---|---|---|
| `CAIRNML_HTTP_PORT` | The address clients use: the web app, the API and the sign-in service. The address then needs the port, for example `http://<server-ip>:8081/cairnml/`, and so does the argument of `cairnml init`. | `80` |
| `CAIRNML_STORAGE_PORT` | Object storage, which clients reach through presigned URLs | `9000` |
| `CAIRNML_STORAGE_CONSOLE_PORT` | The storage console, on this machine only | `9001` |

Two more ports are not published: the API and the sign-in service listen only inside the stack's own network and are reached through the proxy, so nothing on the machine can clash with them. You can still change them, and the proxy, the health checks and the setup script follow.

| Setting in `deploy/.env` | What | Default |
|---|---|---|
| `CAIRNML_API_PORT` | The API, inside the stack | `8008` |
| `CAIRNML_IDP_PORT` | The sign-in service (Keycloak), inside the stack | `8180` |

Run `deploy/scripts/bootstrap.sh` again after changing a port.

The server builds the addresses it hands out (sign-in redirects, the identity provider's issuer, storage links) from the address the proxy received. It believes the forwarded address headers only from the proxies in `CAIRNML_TRUSTED_PROXIES`, which by default are loopback and the Docker network of the stack. If another reverse proxy sits in front of the stack, add its range there. A deployment with a fixed address sets `CAIRNML_PUBLIC_ORIGIN`: the server then ignores the Host of every request.

Clients and agents reach the stack on the first two ports, so the machine's firewall must let them in on `CAIRNML_HTTP_PORT` and `CAIRNML_STORAGE_PORT`. The storage console on `CAIRNML_STORAGE_CONSOLE_PORT` answers on loopback only.

## Repositories and datasets

Code repositories, datasets (a Git repository with a `dataset.yaml`) and registries of datasets are one kind of record, listed in the web app under **Repositories & Datasets** and with `cairnml repository` in the terminal. One mechanism reads them all.

- **Listing.** A run lists the repositories it uses in its project; `cairnml repository add` or the **Add** button lists one before a run. A repository is **non-shared** (owned by the user who listed it, passed on through projects) or **shared** (owned by the admin, visible to every user, read with a company credential).
- **Credentials.** A credential is assigned to a user, never to a project. How a run reads a repository: the project owner's assignment, then the runner's own (with a warning), then anonymously when the repository is public (also, with a warning, when the assigned credential fails on a public repository). There is no company or host fallback: otherwise the repository is not readable and the web app asks for an assignment before dispatch. The owner of the record is no fallback.
- **Reading.** Whether a repository is public is decided with a git discovery request, never the host's REST API, so the 60-requests-an-hour limit never applies. The entries of a registry are read over git too (a shallow clone with the server's `git`), with the token of the credential that reads it when it is private. That git does not follow a redirect and connects only to the address the server checked (it needs git 2.37 or newer), so a repository that has moved must be listed under its new address. A GitHub App's token is still issued through the App's API.
- **Public repositories.** A repository the host serves without a credential gets no token: the job clones it anonymously.

**Registries.** A registry is a repository with one file per dataset (`datasets/<name>.yaml`, optionally `metadata/<name>.json`). It is read once when it is listed and again with **Refresh**; its entries have no credential of their own. A public registry such as `cairnml-dataset-registry` needs nothing set up; a private one needs a credential assigned to it first.

## Settings reference

The settings a user may set are in `deploy/.env`, copied from [`deploy/.env.example`](deploy/.env.example) by the setup script. Anything not listed here is internal to the stack.

| Setting | Default | What it is for |
|---|---|---|
| `KC_ADMIN` | `cairnadmin` | The admin's name, in Keycloak and in CairnML. Must not be `kcadmin`. See [First sign-in](#first-sign-in). |
| `KC_ADMIN_PASSWORD` | generated | The Keycloak administrator's password (master realm). Change it, then run `deploy/scripts/bootstrap.sh` again. |
| `CAIRNML_ADMIN_PASSWORD` | generated | The admin's password for the CairnML sign-in. Change it, then run `deploy/scripts/bootstrap.sh` again. |
| `CAIRNML_HTTP_PORT` | `80` | The port of the one address clients use. See [Ports](#ports). |
| `CAIRNML_STORAGE_PORT` | `9000` | The port of object storage, which clients reach. See [Ports](#ports). |
| `CAIRNML_STORAGE_CONSOLE_PORT` | `9001` | The port of the storage console, on loopback only. |
| `CAIRNML_STORAGE_PUBLIC_URL` | empty | The address clients use for object storage, when it differs from the address they used for the server. Empty: the same address, on `CAIRNML_STORAGE_PORT`. |
| `CAIRNML_S3_ACCESS_KEY` | `cairnml-server` | The object storage user of the server. Its secret is in `secrets/cairnml/s3_secret_key`. |
| `RUSTFS_ROOT_USER` | `rustfsadmin` | The root user of object storage, used by its setup job. |
| `RUSTFS_ROOT_PASSWORD` | generated | The password of that root user. Keep it secret: the storage port is open to the network. |
| `CAIRNML_HOME` | `~/.local/share/cairnml` | Where the data and secrets are kept. See [Operate the server](docs/operations/operate.md). |
| `CAIRNML_API_PORT` | `8008` | The API, inside the stack. |
| `CAIRNML_IDP_PORT` | `8180` | The sign-in service, inside the stack. |
| `CAIRNML_COOKIE_SECURE` | `false` | Keep `false`: the first release serves plain HTTP only. See [Network and security](#network-and-security). |
| `CAIRNML_PUBLIC_ORIGIN` | empty | A fixed address for the stack, with scheme and port, when clients should not use the address they typed. Empty for a LAN. See [Connect the clients](#connect-the-clients). |
| `CAIRNML_TRUSTED_PROXIES` | `["127.0.0.0/8","::1/128","172.16.0.0/12"]` | The JSON list of proxies whose forwarded address headers the server believes. Headers from other addresses are ignored and logged. Add the range of a reverse proxy in front of the stack. See [Ports](#ports). |
| `GITHUB_API_URL` | `https://api.github.com` | The GitHub API the App uses. Change it only for GitHub Enterprise Server. |
| `CAIRNML_WEB_DIR` | empty | A checkout of the web app to build instead of the pinned one. See `scripts/fetch-sources.sh`. |

## Compatibility

Each component has its own version number, and the numbers are not related: server 0.0.3 does not mean SDK 0.0.3. A published server image is built from the exact SDK commit that the release tagged (the agent is part of the SDK), and from the newest commit of the web app's `main` (named by `docker/build/web-ref`). The release workflow passes those commits in, so the image matches the release. Locally, `scripts/fetch-sources.sh` takes `SDK_REF` and `AGENT_REF` (default `main`).

- **Use the SDK and the agent at the commits the pins name.** A client installed from another source may work, but it is not tested with this server.
- **Differences from upstream ClearML.** The commands, the dataset workflow, the sign-in and the storage differ from upstream. The [compatibility matrix](docs/compatibility/README.md) lists each area with its status and migration path: CLI commands ([CLI migration](docs/compatibility/cli-migration.md)), datasets ([Dataset migration](docs/compatibility/dataset-migration.md)), sign-in and storage ([Auth and storage](docs/compatibility/auth-and-storage.md)). The agent's app metering and proxy path is not supported ([Agent metering](docs/compatibility/agent-metering.md)).
- **API version.** Clients name the API version in the address (`/cairnml/api/v2.41/...`). The server's API level is 2.41. Each endpoint has one definition block per change, labelled with the API version in which that definition began (at most five per endpoint). A request for version V is served by the newest block whose version is at most V, so a client built for an older version keeps working for every endpoint that did not change since. A request below the oldest block of an endpoint is refused. The device sign-in (enrolment, token exchange, job tokens) uses the API level. The sign-in addresses have no version: the callback address the identity provider redirects to (`/cairnml/api/login.idp_callback`) and the address a logout returns to (`/cairnml/api/login.idp_start`) are listed in the realm, and a version in them would stop matching after an upgrade. A request without a version is served by the newest version.

## Running the server's tests

The unit tests are the ones CI runs (`.github/workflows/ci.yml`), on Python 3.11, as in the image:

```bash
python3 -m pip install --require-hashes -r apiserver/requirements.lock
python3 -m pip install pytest
python3 -m pytest -q -m "not integration" apiserver/tests
```

Most of the unit tests use MongoDB, which must run on `127.0.0.1:27017` (the default). Without it they wait for the connection to time out, so start MongoDB first. The tests marked `needs_redis` are skipped when no Redis answers on the configured address (`localhost:6379` by default), so Redis is optional for a local run. The tests marked `integration` need Elasticsearch and a running server; they run in the end-to-end suite, see [E2E.md](docs/e2e_testing/E2E.md).

## Architecture

The flows of the common operations are in [`docs/architecture/flows/`](docs/architecture/flows/README.md): sign-in, device enrolment, token exchange, job tokens, job execution, task logging, database management and the trust model. Each page has a sequence diagram.

## Next steps

Once the clients are connected, continue with the [CairnML examples](https://github.com/gianlucapargaetzi/cairnml-examples).

## Operate the server

Upgrading, backing up and restoring the server, its ports and firewall, and removing it are in [Operate the server](docs/operations/operate.md).

## Having problems

1. Look up the symptom in [Troubleshooting](docs/operations/troubleshooting.md).
2. Check the [open issues](https://github.com/gianlucapargaetzi/cairnml-server/issues).
3. If your problem is not listed, [open a new issue](https://github.com/gianlucapargaetzi/cairnml-server/issues/new) with the command you ran, the output of `docker compose logs`, and the full error message.

## License

Server Side Public License v1, see [LICENSE](LICENSE). Unofficial fork of ClearML, see [DISCLAIMER.md](DISCLAIMER.md).
