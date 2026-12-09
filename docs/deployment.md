# Pileated deployment

## Architecture

GitHub is the source of truth. A systemd timer runs an installed, application-specific poller every five minutes on Pileated. It selects the highest published stable semantic version from the public Releases API, regardless of publication order, fetches the tag and builds the image locally. Drafts and prereleases are excluded, and the poller refuses downgrades. Pull request merges do not deploy. No registry, webhook, or deployment runner is involved. The poller lives under `/usr/local/lib/holiday-characters`, outside the mutable checkout, and records the successful release and commit under `/var/lib/holiday-characters-deploy`.

The production Compose file joins the existing external `inference` network and a private application network. The service uses `http://ollama:11434`, binds `127.0.0.1:8085`, and mounts persistent data at `/app/data`. Its HTTP health check establishes only that the application endpoint responds. It does not establish successful Ollama inference; test inference separately during production validation.

The v0.3.0 application adds the North Pole Guidebook and deterministic temporal context at inference time. It does not change the SQLite schema: the existing schema v5, Pileated release poller, persistent data mount, and nightly Restic backup arrangements remain applicable. The Thanksgiving-based active communication season is informational; messages can still arrive year-round, and this release does not initiate messages.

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

`/srv/data/holiday-characters` persists across image replacements. It is runtime state and must stay out of Git. The application uses `DATABASE_PATH` (production: `/app/data/characters.db`). Newly created database directories use mode `0700` and new database files use mode `0600`; existing directories are not chmodded. The bind-mounted host directory must be writable by the container's non-root `appuser` (UID/GID from the image). For an existing database, stop all writers, preserve a backup, then set its owner to the container's numeric `appuser` UID/GID and its mode to `0600`; set the host data directory owner to that UID/GID and mode to `0700` if it is intended to be application-private. Do not recursively chmod unrelated files.

### Administrative inspection and backups

Use the CLI on a host with the application package installed, or inside the container, and set `DATABASE_PATH` to the database location. Inspection refuses to create a missing source database:

```sh
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin status
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin users
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin delete-user '<exact-id>' --confirm-user '<exact-id>'
```

Create a validated backup at a new, explicit destination. It uses SQLite's online backup API, validates integrity and foreign keys, and publishes atomically only after validation. Existing destinations are never overwritten:

```sh
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin backup /srv/backups/holiday-characters/characters-$(date +%F-%H%M%S).db
```

This host-compatible invocation can be called by Pileated's existing nightly Restic staging process; stage the resulting backup file into the existing Restic source directory. This repository does not install or change any backup jobs:

```sh
docker compose -p holiday-characters -f /srv/apps/holiday-characters/compose.pileated.yaml --env-file /srv/apps/holiday-characters/.env.pileated exec -T app python -m holiday_characters.admin backup /app/data/backups/characters-$(date +%F-%H%M%S).db
```

The mounted data directory must permit the container user to create the backup subdirectory. Backups are mode `0600`; protect and retain them as private conversation data.

### Offline restore

1. Disable release polling and stop the application container and every persistent console/background worker that can write to the database.
2. Validate the selected backup while it is still separate from the live path:

   ```sh
   DATABASE_PATH=/srv/backups/selected.db python3 -m holiday_characters.admin status
   ```

   Require schema version 5 (or a version supported by the application), `integrity_check: ok`, and zero foreign-key violations.
3. Preserve the current database as a recovery copy, then replace it while writers remain stopped. Move each existing sidecar (`-wal`, `-shm`, and `-journal`) beside the recovery copy before installing the backup; never leave a stale sidecar beside the replacement database:

   ```sh
   data=/srv/data/holiday-characters
   stamp=$(date +%F-%H%M%S)
   if [ -e "$data/characters.db" ]; then sudo mv "$data/characters.db" "$data/characters.db.pre-restore-$stamp"; fi
   for suffix in -wal -shm -journal; do
     if [ -e "$data/characters.db$suffix" ]; then sudo mv "$data/characters.db$suffix" "$data/characters.db.pre-restore-$stamp$suffix"; fi
   done
   app_uid=$(docker run --rm --entrypoint id holiday-characters:0.2.0 -u appuser)
   app_gid=$(docker run --rm --entrypoint id holiday-characters:0.2.0 -g appuser)
   sudo install -o "$app_uid" -g "$app_gid" -m 0600 /srv/backups/selected.db "$data/characters.db"
   ```

   The commands read the numeric IDs from the selected production image; use the exact known-good image tag if restoring another release. If the database did not previously exist, skip its `mv`. Keep the recovery copy and its sidecars private.
4. Run the status command against the restored file again, start the application, verify `/health`, then make a persistent Santa conversation and confirm it survives an application restart. Re-enable release polling after validation.

Never restore a historical snapshot automatically during ordinary application recovery. A restore returns the database to the snapshot point and loses messages written after that snapshot.

### Controlled first deployment of v0.2.0

This release introduces persistent conversation data and schema v5. Carry out these steps on Pileated only after v0.2.0 has been explicitly approved and published as a stable release.

1. Record the current deployed version and commit from `/var/lib/holiday-characters-deploy/deployed-release`. Check the timer/service status, current Compose configuration, running image, and `/health`; record that the existing production release is healthy.
2. Temporarily disable polling with `sudo systemctl disable --now holiday-characters-deploy.timer`. Confirm no deployment service is running and no database writer or persistent console/episode worker is active.
3. Check whether `/srv/data/holiday-characters/characters.db` exists. If it does, create a uniquely named pre-deployment backup using the online backup command above, then run `status` on that backup and require a clean integrity and foreign-key check. If there is no existing database, record that explicitly; do not attempt to back up a nonexistent path.
4. Review and approve the release, then publish v0.2.0. Only after publication, manually start `holiday-characters-deploy.service`; inspect its journal and deployed-release record. The poller selects published stable releases and does not deploy a PR merge by itself.
5. Confirm the persistent data mount and ownership. Explicitly initialize or migrate schema v5 with `docker compose -p holiday-characters -f compose.pileated.yaml --env-file .env.pileated exec -T app python -m holiday_characters.admin init`, then run the same command with `status`. Require schema version 5, `integrity_check: ok`, and zero foreign-key violations. The health-only HTTP application startup does not initialize SQLite; on a fresh install, `init` creates the database file and schema.
6. Verify `/health`, inspect application logs for errors, exercise a real Santa inference using a persistent user identifier, restart/recreate the application, and confirm the Santa conversation resumes. Check the CLI counts and integrity again.
7. Re-enable ordinary polling with `sudo systemctl enable --now holiday-characters-deploy.timer` and verify its next run is scheduled.

If application rollback is needed, disable polling, stop the app, check out the known-good application release/commit and recreate its version-specific image as described above. Keep the live database in place unless the old application cannot read the migrated schema. For a database rollback, stop all writers and use the offline restore procedure with the pre-deployment snapshot. That restore loses all messages written after the snapshot; preserve a separate copy of the current database first. Do not couple ordinary container recovery to snapshot restoration.

### v0.3.0 release validation

v0.3.0 changes character canon and adds inference-time calendar context only. It has no database migration or initialization requirement; the existing SQLite schema v5 and Pileated deployment and backup arrangements remain applicable. Follow the ordinary approved stable-release deployment process above, then validate HTTP health and separately test a Santa inference. Do not treat the informational communication season as a scheduler or message initiator.
