# Pileated deployment

## Architecture

GitHub is the source of truth. A systemd timer runs an installed, application-specific poller every five minutes on Pileated. It selects the highest published stable semantic version from the public Releases API, regardless of publication order, fetches the tag and builds the image locally. Drafts and prereleases are excluded, and the poller refuses downgrades. Pull request merges do not deploy. No registry, webhook, or deployment runner is involved. The poller lives under `/usr/local/lib/holiday-characters`, outside the mutable checkout, and records the successful release and commit under `/var/lib/holiday-characters-deploy`.

The production Compose file joins the existing external `inference` network and a private application network. The service uses `http://ollama:11434`, binds `127.0.0.1:8085`, and mounts persistent data at `/app/data`. Its HTTP health check establishes only that the application endpoint responds. It does not establish successful Ollama inference; test inference separately during production validation.

## Initial Pileated installation

Install Docker Engine and the Compose plugin, `git`, `curl`, `jq`, `flock`, Python-independent systemd tools, and ensure the existing external `inference` network is present. The inference network and Ollama are shared infrastructure; do not modify them as part of this installation.

Create the directories and ownership:

```sh
sudo install -d -o john -g john -m 0750 /srv/apps/holiday-characters
sudo install -d -o john -g john -m 0750 /srv/data/holiday-characters
sudo install -d -o john -g john -m 0750 /var/lib/holiday-characters-deploy
sudo install -d -o root -g john -m 0750 /usr/local/lib/holiday-characters
```

The host data directory must be writable by the application container's non-root `appuser` (currently UID/GID created by the Dockerfile). For reliable bind-mount permissions, set it to the UID/GID used by that image, or adjust ownership to the image's `appuser` after confirming its numeric IDs. The checkout, `.env.pileated`, and deployment state must be readable/writable by `john`; keep `.env.pileated` mode `0600`. The poller and unit files should be root-owned and not writable by `john`, because Docker access permits effectively root-equivalent host control.

Copy the release poller to `/usr/local/lib/holiday-characters/deploy-release.sh`, set root ownership and mode `0755`, and copy the service and timer units to `/etc/systemd/system/`. The service template sets `GITHUB_REPOSITORY=JohnMThompson/holiday-characters`; the poller also uses this as its default, and the service environment can override it.

Create `/srv/apps/holiday-characters/.env.pileated` with production values; do not reuse the development `.env` or copy its host networking or bridge settings:

```dotenv
APP_ENV=production
OLLAMA_BASE_URL=http://ollama:11434
OLLAMA_MODEL=gemma3:4b
OLLAMA_TIMEOUT=120
DATABASE_PATH=/app/data/characters.db
```

Set this file to mode `0600`. The Compose project is `holiday-characters`; Compose uses the fixed production port, network names, and data path. Do not store credentials or personal data in this file or repository.

## First deployment and timer control

Manually run the service once to install the newest stable release and verify it:

```sh
sudo systemctl daemon-reload
sudo systemctl start holiday-characters-deploy.service
sudo systemctl status holiday-characters-deploy.service
```

Enable five-minute polling only after validating the manual deployment:

```sh
sudo systemctl enable --now holiday-characters-deploy.timer
systemctl list-timers holiday-characters-deploy.timer
```

Disable polling while leaving the running application untouched:

```sh
sudo systemctl disable --now holiday-characters-deploy.timer
```

For an intentional administrative shutdown, disable the timer first, then stop the application. Otherwise, the next poll detects the stopped service and attempts to recover the recorded release.

Manual invocation is also available with `sudo systemctl start holiday-characters-deploy.service`. The unit runs as `john`; the lock also protects manual runs outside systemd. Membership in Docker's group grants broad host privileges, including the ability to mount and modify host files. Restrict access to the deployment account and protect its credentials and SSH session.

## Status and logs

```sh
sudo systemctl status holiday-characters-deploy.timer holiday-characters-deploy.service
sudo journalctl -u holiday-characters-deploy.service --since today
cat /var/lib/holiday-characters-deploy/deployed-release
cd /srv/apps/holiday-characters && APP_VERSION="$(awk '{print $1}' /var/lib/holiday-characters-deploy/deployed-release)" docker compose -p holiday-characters -f compose.pileated.yaml --env-file .env.pileated ps
curl --fail http://127.0.0.1:8085/health
```

For production smoke testing, check HTTP health, inspect container logs, then separately perform an actual character inference through the application and confirm the selected model is available on shared Ollama. The HTTP check alone is insufficient.

## Rollback and recovery

The poller records a release only after the candidate responds to the bounded HTTP health check. Candidate checkout and image build finish before application replacement begins; build failures restore the previous source checkout and leave the running container untouched. Before replacing a working release it verifies that the recorded previous image exists. Once replacement begins, failure restores the previous checkout and recreates the service from that version-specific image. The production environment file and bind-mounted application data remain in place. A failed first deployment is taken down and leaves no deployed-version record. A failed candidate is recorded separately in `failed-release`; the poller skips that same release on later timer runs, so it does not repeatedly interrupt the running app. A newer stable release is still considered. To deliberately retry a failed release after investigation, remove `/var/lib/holiday-characters-deploy/failed-release` and manually invoke the service.

On each poll, deployed application recovery runs before candidate selection. It uses the recorded deployed version, commit, and that release's checked-out Compose configuration, so a quarantined candidate, refused downgrade, or unavailable newer release cannot block recovery. The poller checks both that the app container is running and that HTTP health responds. A healthy app is left alone. If it is missing or unhealthy, it attempts one recreation from the existing versioned image without rebuilding. If that attempt fails, `failed-recovery` records the deployed version and commit; subsequent polls continue health checks but do not recreate that deployment again. Health recovery clears the marker, as does successful deployment of a newer release. An administrator can remove `/var/lib/holiday-characters-deploy/failed-recovery` to explicitly retry recovery. Disable the timer before planned maintenance. If automatic recovery cannot restore health, inspect the journal and container logs, then manually select a known-good release and image:

```sh
cd /srv/apps/holiday-characters
git checkout --detach <known-good-commit>
APP_VERSION=<known-good-version> docker compose -p holiday-characters -f compose.pileated.yaml --env-file .env.pileated up -d --no-build --force-recreate app
curl --fail http://127.0.0.1:8085/health
```

After validating recovery, update `deployed-release` to `<known-good-version> <known-good-commit>` using a temporary file and atomic rename. Do not remove `/srv/data/holiday-characters` during rollback.

## Updating installed tooling

Review changes on Loon and merge through the normal PR process. Repository configuration and deployment tooling installed on Pileated are separate: updating `compose.pileated.yaml` in Git does not update the installed poller, and a source release cannot replace the root-owned poller. After a reviewed poller or unit change, copy the poller and unit files to their root-owned installation paths on Pileated and run `systemctl daemon-reload` after unit changes. Tooling updates do not themselves deploy an application release.

### Safe upgrade from v0.1.0 to v0.1.1

1. On Loon, review and validate the v0.1.1 changes and merge the PR without deploying from this workstation.
2. On Pileated, disable the deployment timer, then install only the reviewed v0.1.1 poller and any changed unit files. Do not overwrite the production Compose file in the deployed checkout: Git retrieves the tagged release's Compose configuration as part of deployment. Keep `/srv/apps/holiday-characters/.env.pileated`, `/srv/data/holiday-characters`, and `/var/lib/holiday-characters-deploy` intact. Run `systemctl daemon-reload` if unit files changed.
3. Start `holiday-characters-deploy.service` manually and inspect its journal. It will select the highest stable version and deploy v0.1.1 if published; this repository change does not publish that release.
4. Verify the recorded release, running container, HTTP health, logs, and a real Santa inference. Re-enable the timer only after validation.

The v0.1.1 Compose `restart: unless-stopped` policy takes effect when the app container is next created or recreated. Administrative stop commands require the timer disabled first, or polling will recover the app.

## Data and backups

`/srv/data/holiday-characters` persists across image replacements. It is runtime state and must stay out of Git. The current application has no automated production backup mechanism. Before enabling any future persistent conversation or memory feature, define and test a backup and restore procedure, retention policy, and protection for any personal data. Backups must not include production data in this repository.
