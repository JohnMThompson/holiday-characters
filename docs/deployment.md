# Pileated deployment

## Architecture

GitHub is the source of truth. A systemd timer runs an installed, application-specific poller every five minutes on Pileated. It selects the highest published stable semantic version from the public Releases API, regardless of publication order, fetches the tag and builds the image locally. Drafts and prereleases are excluded, and the poller refuses downgrades. Pull request merges do not deploy. No registry, webhook, or deployment runner is involved. The poller lives under `/usr/local/lib/holiday-characters`, outside the mutable checkout, and records the successful release and commit under `/var/lib/holiday-characters-deploy`.

The production Compose file joins the existing external `inference` network, the private `app_private` network, and the existing external Caddy `web` network with the service-level alias `holiday-characters`. Because `web` is shared, network membership alone does not isolate this app from other network members. Restrict public access through Caddy routing: only the exact `POST /webhooks/twilio/sms` path should proxy to the app. The app continues to bind `127.0.0.1:8085` on the host and publishes no additional port. Configure `TWILIO_WEBHOOK_BASE_URL=https://holiday-characters.johnthompson.io` because the application appends `/webhooks/twilio/sms` during signature validation. The web network must already exist; its creation and Caddy routing belong to the separate ingress work item. The health check establishes only that the application endpoint responds, not successful Ollama inference.

The v0.4.0 application adds participant-initiated Santa SMS and migrates SQLite schema 5→6→7. The campaign delivery change adds schema 8 for durable campaign claims; initialize it deliberately with the admin command before enabling SMS or campaign delivery. Both remain disabled by default. Release polling selects only published stable versions; a merge or feature branch does not deploy.

### v0.4.0 controlled personal-use deployment (December 14, 2026)

The v0.4.0 commit `08a10534311a4520a42f381bc2c8c89d355fa5a2` was deployed on Pileated for controlled personal use. This was not a public launch. The schema 5→7 migration was performed offline after validated backups. The app listened on loopback port 8085, used Gemma 3 4B through Ollama, and joined the shared web network with the `holiday-characters` alias. Caddy restricted HTTPS ingress to `POST /webhooks/twilio/sms`; the public health route was unavailable. SMS was enabled for one allowlisted participant. No credential values, participant identifiers, or private conversation contents belong in this repository.

Observed acceptance included:

- Signed enrollment JOIN/YES and a natural SMS conversation; unsigned and invalid-signature requests were rejected.
- Explicitly confirmed list addition and subsequent retrieval, application restart persistence, and HELP/STOP behavior including silence after STOP.
- START/JOIN/YES re-enrollment with memory preserved.
- Approximate 5–10 second reply latency in this use; this is an observation, not a benchmark or SLA.
- Final schema 7 database status reported integrity `ok` and zero foreign-key violations. All 16 character jobs were submitted and accepted by the provider; this does not establish delivery receipts.
- An encrypted Restic snapshot was restored in isolation. The restored 144 KiB database passed schema, integrity, and foreign-key checks and matched all ten application tables row-for-row. This is not full host disaster recovery. An intermediate revoked database state was not independently inspected.

The release poller and scheduled backups were enabled after validation. The validated snapshot was created on Chickadee at 20:56 UTC on December 14, 2026 (snapshot `dea433b1`). Keep operational records free of secrets, phone numbers, and transcripts.

At v0.4.0, public enrollment, proactive outreach and MMS were unavailable. Known character gaps are linked in issues [#8](https://github.com/JohnMThompson/holiday-characters/issues/8) and [#9](https://github.com/JohnMThompson/holiday-characters/issues/9): false persistence claims, natural wish intent and contextual list retrieval gaps, and occasional repetitive expressions. Keep explicit confirmation and deterministic memory authority. Do not claim comprehensive compliance, delivery verification, or full disaster recovery.

### v0.5.0 production rollout (December 18, 2026)

The operator paused release polling, verified backups, rehearsed schema 7 → 8 with exact row equality across the ten original tables, stopped production writers, preserved a recovery copy and explicitly migrated under the backup lock. The candidate passed health, two-way SMS, HTTPS GET for all seven JPEGs, and a controlled MMS receipt using a separate test campaign ID. A post-migration off-host snapshot passed isolated schema, integrity and foreign-key checks.

After publication, the operator started the existing poller service once. It deployed and recorded v0.5.0 at `f535644c9d8c58c20a506e999c7d6c4184e2baf8`. The image and HTTP health were verified and automatic polling resumed. The poller does not migrate or revert SQLite. Use a schema-compatible image for recovery and preserve live data before considering an older backup.

Pileated's separate campaign timer was then enabled for December 20–25 Central Time. The host timer controls activation and selects SMS-allowlisted numbers with active enrollment. The one-shot CLI's environment flag remained off. The first tick was scheduled for December 20 at 4 p.m. Central. No scheduled delivery had yet been observed.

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

Create a validated SQLite backup at a new, explicit destination. It uses SQLite's online backup API, validates integrity and foreign keys, and publishes atomically only after validation. Existing destinations are never overwritten. Confirm the live root-owned backup wrapper's actual name and flags on Pileated before integrating this invocation; the installed gate must support the deployed schema. On December 18 the Holiday Characters gate accepted schemas 7 and 8:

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

### Manual schema migration and SMS activation reference

The v0.4.0 migration and controlled personal-use acceptance were completed on December 14, 2026 as recorded above. Use this sequence as a reference for a future manual schema migration. Keep the Twilio webhook disconnected and `SMS_ENABLED=false` until all technical and operator acceptance checks pass. This procedure does not install or change the host backup script, Restic job, deploy poller, DNS, or Caddy configuration.

1. Before publishing or selecting the release for a manual migration, disable the deploy poller with `sudo systemctl disable --now holiday-characters-deploy.timer`. Record the deployed version and commit from `/var/lib/holiday-characters-deploy/deployed-release`, timer/service status, running image, Compose file, and health; confirm no deployment is running. Hold the existing nightly backup job through its established operator procedure, coordinate its backup lock, and keep the Twilio webhook disconnected. Do not stop the current app yet.
2. While the old application is running, use the old deployed version's Compose configuration and image to create a private schema-5 online SQLite backup at a new destination. For example, from the old release checkout on Pileated, with `APP_VERSION` set to the version recorded above: `APP_VERSION=<deployed-version> docker compose -p holiday-characters -f compose.pileated.yaml --env-file .env.pileated exec -T app python -m holiday_characters.admin backup /app/data/backups/pre-v040-$(date +%F-%H%M%S).db`. Confirm that this image contains the admin backup command; do not run this `exec` after stopping the container. Validate the backup using the old app's `status` command and require schema 5, integrity `ok`, zero foreign-key violations, and recorded aggregate counts. Use the actual deployed Compose version/path and app image; do not substitute the candidate Compose file or image.
3. Stop the app and all other database writers. Preserve the live DB and SQLite sidecars as a separate private recovery copy; never put stale WAL or SHM files beside a restored native backup. Ensure the existing encrypted Restic process has captured the validated schema-5 backup and verify a separate isolated restore of that backup, including status, schema, integrity, foreign-key check, and counts. The host-installed backup script and Restic job are operator-managed; no repository change updates or installs them automatically. Resolve any backup or isolated-restore failure before proceeding.
4. Prepare `/srv/apps/holiday-characters/.env.pileated` mode `0600` before deploying. Use a restricted Twilio API key for outbound API access and retain the Auth Token only for signature checks. Set `SMS_ENABLED=false`, `SMS_ALLOWED_NUMBERS` to the explicitly approved maximum of five canonical E.164 numbers (empty means nobody), body limit no more than 1600, positive queue capacity, and the exact public origin. Never include credentials, phone numbers, transcripts, or production DBs in Git.
5. With the old app stopped, run the approved new image once as an isolated offline migration task. Do not start the new application or its worker until migration and status validation complete. For example, mount only the production data directory and pass no `.env` file or Twilio environment:

   ```sh
   docker run --rm --network none \
     --mount type=bind,src=/srv/data/holiday-characters,dst=/app/data \
     --env DATABASE_PATH=/app/data/characters.db \
     holiday-characters:<approved-version> \
     python -m holiday_characters.admin init
   ```

   Initialization applies schema migrations 5→6→7 transactionally. Run `status` in the same isolated manner; require schema 7, integrity `ok`, zero foreign-key violations, expected counts, preserved conversation rows, and preserved schema-6 consent rows. Only after these checks pass, start the new app with SMS disabled; confirm `/health`, local inference, and persisted conversation behavior.
6. Before any SMS acceptance after a future schema migration, coordinate the reviewed update of the root-installed nightly backup script if its supported schema is outdated. Run that updated script using its actual documented command and flags; verify the schema-7 SQLite backup, encrypted Restic snapshot, and separate isolated restore with integrity, foreign-key, schema, and count checks. Do not imply that the application release updates this installed script. Do not proceed to SMS if any backup verification fails.
7. The poller attempts old-application recovery before candidate selection and uses the previously recorded release's Compose file and image. Keep polling disabled through migration and validation; the old app may not be able to start against schema 7. Before any new messages are accepted, recovery may restore the known-good old app and validated schema-5 DB together. After messages arrive, never restore old data automatically: preserve the live v7 DB and reconcile all post-snapshot messages/consent changes before considering any older backup.
8. Live launch acceptance is a separate operator go/no-go. First validate local app behavior, database state and backup/restore, external TLS, exact route/method behavior, and regression checks while the provider webhook is disconnected. Then set `SMS_ENABLED=true`, keep the provider webhook disconnected, and POST unsigned and invalidly signed requests to the SMS route. Require HTTP 403 and confirm that neither request generated a job. If the check passes, connect the provider's Messaging Service webhook and test allowlisted JOIN→YES enrollment and conversation, persistence through app restart, STOP then START→JOIN→YES re-enrollment, nonallowlisted denial, and provider logs for personal-data leakage. Confirm sender identification after the conversational `Santa:` prefix is removed, sample/campaign implications, and actual provider MMS and `OptOutType` behavior. Do not claim campaign compliance or provider opt-out behavior is verified before these live checks. Keep public site wording at not-yet-available until separate launch approval.
9. Re-enable deploy polling only after the application and migration are stable. Eventual public instructions should specify JOIN then YES, and START then JOIN then YES for re-enrollment; publish them in a separate launch change after operator go/no-go.

For rollback before accepting new messages, disable the poller and stop the app. A private recovery copy of the live database may retain its matched SQLite sidecars together. When restoring the validated native schema 5 backup, install the backup by itself and do not restore stale WAL, SHM, or journal files beside it; first preserve any existing database and sidecars as a separate recovery copy. Restore the known-good old application image/Compose from its recorded version. For recovery after new messages, do not overwrite the live v7 database: first preserve it and reconcile all post-snapshot messages/consent changes; ordinary application recovery must never automatically restore a historical DB. Keep the single worker. Revocation cancels queued/ready work but cannot recall an in-flight provider request. An uncertain send is quarantined and never resent automatically; `submitted` means accepted by the provider, not delivered.

### Participant deletion and retention

For a deletion request, disable the deploy timer, confirm no deploy is running, stop the app worker and all other DB writers, then run `python -m holiday_characters.admin delete-user '<exact-id>' --confirm-user '<exact-id>'` against the production DB. Confirm success and inspect aggregate counts without printing phone numbers or transcript data. Restart the app, then re-enable the timer. The command deletes conversation/identity data and scrubs job bodies/replies; provider-blocked consent and message-SID replay guards remain. Existing encrypted snapshots retain historical copies until the operator's Restic retention expires them; set retention consistent with the established policy. A send already in flight may still reach the provider.

### v0.3.0 release validation (historical)

v0.3.0 changed character canon and added inference-time calendar context only. At that release, the database was schema v5; see the v0.4.0 procedure above for the schema 5→6→7 migration.
