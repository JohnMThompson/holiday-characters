# Pileated deployment

## Architecture

GitHub is the source of truth. A systemd timer runs an installed, application-specific poller every five minutes on Pileated. It selects the highest published stable semantic version from the public Releases API, regardless of publication order, fetches the tag and builds the image locally. Drafts and prereleases are excluded, and the poller refuses downgrades. Pull request merges do not deploy. No registry, webhook, or deployment runner is involved. The poller lives under `/usr/local/lib/holiday-characters`, outside the mutable checkout, and records the successful release and commit under `/var/lib/holiday-characters-deploy`.

The production Compose file joins the existing external `inference` network, the private `app_private` network, and the existing external Caddy `web` network with the unique alias `holiday-characters`. Caddy can reach only the configured app service using that alias; the app continues to bind `127.0.0.1:8085` on the host and publishes no additional port. The public Caddy route is `POST https://holiday-characters.johnthompson.io/webhooks/twilio/sms`; only that exact method and path should proxy to the app. Configure `TWILIO_WEBHOOK_BASE_URL=https://holiday-characters.johnthompson.io` because the application appends `/webhooks/twilio/sms` during signature validation. The web network must already exist; its creation and Caddy routing belong to the separate ingress work item. The health check establishes only that the application endpoint responds, not successful Ollama inference.

The v0.4.0 application adds participant-initiated Santa SMS and migrates SQLite schema 5→6→7. SMS remains disabled by default. Release polling selects only published stable versions; a merge or this feature branch does not deploy. Do not enable the timer or webhook as part of implementation review.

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

Use the CLI on a host with the application package installed, or inside the container, and set `DATABASE_PATH` to the database location. Inspection refuses to create a missing source database. An online backup may run only when coordinated with the host's backup lock; schema-changing maintenance also requires the nightly backup process to be held through its operator procedure:

```sh
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin status
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin users
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin delete-user '<exact-id>' --confirm-user '<exact-id>'
```

Create a validated SQLite backup at a new, explicit destination. It uses SQLite's online backup API, validates integrity and foreign keys, and publishes atomically only after validation. Existing destinations are never overwritten. Confirm the live root-owned backup wrapper's actual name and flags on Pileated before integrating this invocation; its schema 5 validation must be updated and reviewed to accept schema 7:

```sh
DATABASE_PATH=/srv/data/holiday-characters/characters.db python3 -m holiday_characters.admin backup /srv/backups/holiday-characters/characters-$(date +%F-%H%M%S).db
```

This container invocation illustrates how to create a snapshot in the mounted data directory. The existing nightly process must stage it to the existing Restic source directory and create an encrypted snapshot. The application repository does not define or install that host job:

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

   Require schema version 7 (or the intended pre-migration version), `integrity_check: ok`, and zero foreign-key violations.
3. Preserve the current database as a recovery copy, then replace it while writers remain stopped. Move each existing sidecar (`-wal`, `-shm`, and `-journal`) beside the recovery copy before installing the backup; never leave a stale sidecar beside the replacement database:

   ```sh
   data=/srv/data/holiday-characters
   stamp=$(date +%F-%H%M%S)
   if [ -e "$data/characters.db" ]; then sudo mv "$data/characters.db" "$data/characters.db.pre-restore-$stamp"; fi
   for suffix in -wal -shm -journal; do
     if [ -e "$data/characters.db$suffix" ]; then sudo mv "$data/characters.db$suffix" "$data/characters.db.pre-restore-$stamp$suffix"; fi
   done
   app_uid=$(docker run --rm --entrypoint id holiday-characters:<known-good-version> -u appuser)
   app_gid=$(docker run --rm --entrypoint id holiday-characters:<known-good-version> -g appuser)
   sudo install -o "$app_uid" -g "$app_gid" -m 0600 /srv/backups/selected.db "$data/characters.db"
   ```

   The commands read the numeric IDs from the selected production image; use the exact known-good image tag if restoring another release. If the database did not previously exist, skip its `mv`. Keep the recovery copy and its sidecars private.
4. Run the status command against the restored file again, start the application, verify `/health`, then make a persistent Santa conversation and confirm it survives an application restart. Re-enable release polling after validation.

Never restore a historical snapshot automatically during ordinary application recovery. A restore returns the database to the snapshot point and loses messages written after that snapshot.

### Controlled v0.4.0 migration and SMS activation

Carry out these steps on Pileated only after v0.4.0 has been explicitly approved and published as a stable release. Keep the Twilio webhook disconnected and `SMS_ENABLED=false` until all technical and operator acceptance checks pass. This procedure does not install or change the host backup script, Restic job, deploy poller, DNS, or Caddy configuration.

1. Record the deployed version/commit, timer/service status, Compose configuration, running image, and health. Disable the deploy poller with `sudo systemctl disable --now holiday-characters-deploy.timer`, confirm no deployment is running, and hold the existing nightly backup job through its established operator procedure. Coordinate the existing backup lock so no online backup overlaps the migration. Stop the app and all other DB writers.
2. Make a private SQLite online backup to a new destination: `docker compose -p holiday-characters -f compose.pileated.yaml --env-file .env.pileated exec -T app python -m holiday_characters.admin backup /app/data/backups/pre-v040-$(date +%F-%H%M%S).db`. Verify that backup using `status`, schema version, `integrity_check`, foreign-key check, and aggregate table counts. Then ensure the existing nightly process stages a successful schema 7 backup and verify an encrypted Restic snapshot and isolated restore. The root-installed backup script currently pins schema 5; coordinate its reviewed update to schema 7 and successful backup/restore validation before accepting SMS messages. Do not install or run an assumed script here.
3. Preserve a separate copy of the pre-migration DB and sidecars, then ensure an encrypted Restic snapshot exists before migration. Start the approved v0.4.0 application with SMS still disabled, and explicitly run `docker compose -p holiday-characters -f compose.pileated.yaml --env-file .env.pileated exec -T app python -m holiday_characters.admin init`. Initialization applies migrations 5→6→7 transactionally; it can also initialize a fresh DB. Run `status` and require schema 7, integrity `ok`, zero foreign-key violations, and expected counts. Check that existing conversation counts and schema-v6 consent records were preserved.
4. Restart the app with SMS disabled. Confirm `/health`, exercise local inference, and verify persisted conversation behavior. The deploy poller attempts old-application recovery before candidate selection. Its recovery uses the previously recorded release's Compose file/image and may fail to start against schema 7. Do not let the timer run during migration. If the old app cannot read v7, recover the old app plus pre-migration DB before accepting new messages. If SMS messages have already arrived, preserve the current v7 DB and reconcile them before restoring an older DB; a snapshot restore loses later writes.
5. Prepare `/srv/apps/holiday-characters/.env.pileated` mode `0600`. Use a restricted Twilio API key for outbound API access; retain the Auth Token only for signature checks. Set `SMS_ENABLED=false` initially, `SMS_ALLOWED_NUMBERS` to the explicitly approved maximum of five canonical E.164 numbers (empty means nobody), body limit no more than 1600, positive queue capacity, and the exact public origin. Never include credentials, phone numbers, transcripts, or production DBs in Git.
6. Configure the provider's Messaging Service webhook only after local health, external TLS, exact route/method behavior, unsigned POST rejection, and regression checks are complete. Perform a real allowlisted JOIN→YES enrollment and conversation, confirm persistence through app restart, STOP then START→JOIN→YES re-enrollment, and nonallowlisted denial. Check provider logs for personal-data leakage. Confirm sender identification after the conversational `Santa:` prefix is removed, sample/campaign implications, and actual provider MMS and `OptOutType` behavior. Do not claim campaign compliance or provider opt-out behavior is verified before these live checks.
7. Re-enable deploy polling only after the application and migration are stable. Operator controls SMS activation; only then change the protected env file to `SMS_ENABLED=true` and connect the webhook. Update public enrollment instructions only when launch is ready; specify JOIN then YES, and START then JOIN then YES for re-enrollment.

For rollback before accepting new messages, disable the poller, stop the app, restore the known-good old application image/Compose from its recorded version and restore the validated pre-migration schema 5 database plus its sidecars. For recovery after new messages, do not overwrite the live v7 database: first preserve it and reconcile all post-snapshot messages/consent changes; ordinary application recovery must never automatically restore a historical DB. Keep the single worker. Revocation cancels queued/ready work but cannot recall an in-flight provider request. An uncertain send is quarantined and never resent automatically; `submitted` means accepted by the provider, not delivered.

### Participant deletion and retention

For a deletion request, disable the deploy timer, confirm no deploy is running, stop the app worker and all other DB writers, then run `python -m holiday_characters.admin delete-user '<exact-id>' --confirm-user '<exact-id>'` against the production DB. Confirm success and inspect aggregate counts without printing phone numbers or transcript data. Restart the app, then re-enable the timer. The command deletes conversation/identity data and scrubs job bodies/replies; provider-blocked consent and message-SID replay guards remain. Existing encrypted snapshots retain historical copies until the operator's Restic retention expires them; set retention consistent with the established policy. A send already in flight may still reach the provider.

### v0.3.0 release validation (historical)

v0.3.0 changed character canon and added inference-time calendar context only. At that release, the database was schema v5; see the v0.4.0 procedure above for the schema 5→6→7 migration.
